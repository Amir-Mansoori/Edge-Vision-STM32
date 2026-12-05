"""
STM32 Ethernet Monitor  --  Nucleo-F767ZI + lwIP

Monitors ICMP ping in both directions:

  * Board -> PC : the firmware pings the PC and reports over UART, one line
                  per event:   "PING seq=12 rtt=1 ms"   /   "PING seq=12 timeout"
  * PC -> Board : this app runs the system `ping` against the board's IP.

UDP: the app listens on port 5005 (packets from the board are logged as
"UDP RX") and can send a payload to the board's port 5006 ("UDP TX").

UART protocol: one text command per line, terminated by "\n" (the firmware
accepts "\r" or "\n").  The board answers with one text line per event.  The
"UART Log" tab has a command line (Up/Down = history) and shows the lines sent
(TX) and received (RX) in different colors.

Requires:  pip install PySide6 pyserial
"""

import csv
import html
import math
import os
import platform
import re
import statistics
import struct
import sys
import time
from collections import deque
from datetime import datetime

import serial
import serial.tools.list_ports

from PySide6.QtCore import QPointF, QProcess, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPen, QPixmap
from PySide6.QtNetwork import QHostAddress, QUdpSocket
from PySide6.QtWidgets import (
    QApplication, QComboBox, QFileDialog, QGridLayout, QGroupBox, QHBoxLayout, QLabel,
    QLineEdit, QMainWindow, QPushButton, QScrollArea, QSpinBox, QSplitter, QTabWidget,
    QTextEdit, QVBoxLayout, QWidget,
)

# --------------------------------------------------------------------------
# Settings
# --------------------------------------------------------------------------
DEFAULT_BOARD_IP = "192.168.1.90"   # IP of the Nucleo (the PC is .100)
BAUDRATE = 115200
HISTORY = 120            # samples shown in each plot
PING_PERIOD_MS = 1000    # PC -> board ping period
RX_FLUSH_S = 0.15        # a UART line without "\n" is flushed after this time

COLOR_BOARD = "#34D399"
COLOR_PC = "#60A5FA"
COLOR_BAD = "#F87171"
COLOR_WARN = "#FBBF24"
COLOR_MUTED = "#929BAA"
COLOR_TX = "#60A5FA"     # lines sent to the board in the UART log
COLOR_RX = "#E5E7EB"     # lines received from the board

# Text commands behind the ping buttons.  Change them here if the firmware
# command names change.
CMD_BOARD_PING_START = "PING START"
CMD_BOARD_PING_STOP = "PING STOP"
CMD_LED_ON = "LED ON"
CMD_LED_OFF = "LED OFF"
CMD_UDP_SEND = "UDP SEND"    # asks the BOARD to send a UDP packet to the PC

UDP_PC_PORT = 5005       # the PC listens here (the board sends to it)
UDP_BOARD_PORT = 5006    # the board listens here (the PC sends to it)
DEFAULT_UDP_PAYLOAD = "L1"

# Image transfer over UDP (see docs/protocol.md): 8-byte big-endian header
# (frame id, chunk index, chunk count, payload length) + up to IMG_CHUNK image bytes
CMD_IMG_SEND = "IMG SEND"        # asks the BOARD to send its stored image to the PC
CMD_IMG_STATUS = "IMG STATUS"    # asks the board to print its image counters on the UART
IMG_BOARD_PORT = 5020            # the board listens here for image chunks
IMG_PC_PORT = 5021               # the PC listens here for the board's chunks
IMG_CHUNK = 1024
IMG_HEADER = 8
BENCH_GAP_MS = 100               # pause between two benchmark runs
BENCH_DIR_NAME = "benchmarks"      # CSV files are saved in this folder next to the app
IMG_TIMEOUT_MS = 1500            # no new chunk for this long -> report what is missing
IMG_SIZES = [("128 × 128", (128, 128)), ("320 × 240", (320, 240))]

# Image viewer zoom choices: (label, factor); factor 0 = fit to the pane
ZOOM_CHOICES = [("Fit", 0), ("1×", 1), ("2×", 2), ("3×", 3), ("4×", 4), ("6×", 6), ("8×", 8)]
# Raw grayscale sizes recognised by their byte count (1 byte per pixel, row by row)
RAW_SIZES = {
    64 * 64: (64, 64), 128 * 128: (128, 128), 160 * 120: (160, 120),
    320 * 240: (320, 240), 640 * 480: (640, 480),
}
COLOR_LED_ON = "#34D399"     # green
COLOR_LED_OFF = "#F87171"    # red


# --------------------------------------------------------------------------
# Parsing helpers (no Qt, easy to test)
# --------------------------------------------------------------------------
_BOARD_TIMEOUT_RE = re.compile(r"PING\s+seq\s*=\s*(\d+)\s+timeout", re.I)
# "PING seq=12 rtt=1 ms"  and also the older "rtt = 1" (no seq)
_BOARD_RTT_RE = re.compile(r"(?:PING\s+seq\s*=\s*(\d+)\s+)?rtt\s*=\s*(\d+)", re.I)
_LED_RE = re.compile(r"LED\w*\s+(?:is\s+)?(ON|OFF)\b", re.I)
# "time=1ms", "time<1ms", "durata=1ms" (Italian Windows), "time=0.345 ms" (Linux)
_PC_RTT_RE = re.compile(r"([=<])\s*(\d+(?:[.,]\d+)?)\s*ms", re.I)


def parse_board_line(line):
    """Classify one UART line from the board.

    Returns ("timeout", seq) | ("reply", seq_or_None, rtt_ms) | ("led", "ON"/"OFF")
    or None when the line is not interesting.
    """
    m = _BOARD_TIMEOUT_RE.search(line)
    if m:
        return ("timeout", int(m.group(1)))
    m = _BOARD_RTT_RE.search(line)
    if m:
        seq = int(m.group(1)) if m.group(1) else None
        return ("reply", seq, float(m.group(2)))
    m = _LED_RE.search(line)
    if m and not line.lstrip().upper().startswith("RX:"):
        return ("led", m.group(1).upper())
    return None


def parse_ping_output(text):
    """RTT in ms from the output of the system `ping`, or None if no reply.

    Only lines that contain a TTL are replies: "Destination host unreachable"
    has none, and the statistics lines ("Minimum = 1ms") are skipped for the
    same reason. "<1ms" is counted as 0.5 ms.
    """
    for line in text.splitlines():
        if "ttl" not in line.lower():
            continue
        m = _PC_RTT_RE.search(line)
        if m:
            if m.group(1) == "<":
                return 0.5
            return float(m.group(2).replace(",", "."))
    return None


def parse_udp_payload(text):
    """Bytes to send from the payload field.

    "hex: 01 02 ff"  (or "0x01 0x02") -> raw bytes;  anything else -> ASCII text.
    Raises ValueError for bad hex.
    """
    text = text.strip()
    low = text.lower()
    if low.startswith("hex:"):
        return bytes.fromhex(text[4:].replace("0x", " ").replace("0X", " "))
    if low.startswith("0x"):
        return bytes.fromhex(text.replace("0x", " ").replace("0X", " "))
    return text.encode("ascii", errors="replace")


def format_payload(data, limit=64):
    """'01 01  |..|' : hex bytes, then the printable characters."""
    shown = data[:limit]
    hex_part = " ".join(f"{b:02X}" for b in shown)
    text_part = "".join(chr(b) if 32 <= b < 127 else "." for b in shown)
    more = f" ... (+{len(data) - limit} bytes)" if len(data) > limit else ""
    return f"[{len(data)} B]  {hex_part}{more}  |{text_part}|"


def guess_raw_size(nbytes):
    """(width, height) of a raw 8-bit grayscale image from its byte count, or None."""
    if nbytes in RAW_SIZES:
        return RAW_SIZES[nbytes]
    side = int(round(nbytes ** 0.5))
    if side > 0 and side * side == nbytes:
        return side, side
    return None


def fit_scale(avail_w, avail_h, img_w, img_h):
    """Scale that makes img_w x img_h fit inside avail_w x avail_h (never below 0.05)."""
    if img_w <= 0 or img_h <= 0:
        return 1.0
    return max(0.05, min(avail_w / img_w, avail_h / img_h))


def gray_bytes_to_qimage(data, width, height):
    """QImage (8-bit grayscale) from raw bytes, or None if the size does not match."""
    if width <= 0 or height <= 0 or len(data) != width * height:
        return None
    # .copy() detaches the QImage from `data`, which may be freed afterwards
    return QImage(bytes(data), width, height, width, QImage.Format.Format_Grayscale8).copy()


def load_gray_image(path):
    """Load a PNG/JPG/BMP or a raw grayscale file as an 8-bit grayscale QImage (None on failure)."""
    if path.lower().endswith((".raw", ".bin")):
        with open(path, "rb") as f:
            data = f.read()
        size = guess_raw_size(len(data))
        return gray_bytes_to_qimage(data, *size) if size else None
    image = QImage(path)
    if image.isNull():
        return None
    return image.convertToFormat(QImage.Format.Format_Grayscale8)


class ImagePane(QGroupBox):
    """One image with zoom. Zoom 0 = fit to the pane; otherwise an integer factor.

    Upscaling uses nearest-neighbour, so every pixel stays a sharp square.
    """

    def __init__(self, title, color):
        super().__init__(title)
        self.base_title = title
        self.qimage = None
        self.zoom = 0

        self.label = QLabel("Nothing yet")
        self.label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.label.setStyleSheet(f"color: {COLOR_MUTED};")
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.scroll.setWidget(self.label)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setStyleSheet(f"QGroupBox {{ color: {color}; font-weight: bold; }}")

        layout = QVBoxLayout(self)
        layout.addWidget(self.scroll)

    def clear(self, text="Nothing yet"):
        self.qimage = None
        self.label.setPixmap(QPixmap())
        self.label.setText(text)
        self.setTitle(self.base_title)

    def set_image(self, qimage):
        self.qimage = qimage
        self.setTitle(f"{self.base_title}   {qimage.width()}×{qimage.height()}")
        self.render()

    def set_zoom(self, zoom):
        self.zoom = zoom
        policy = (Qt.ScrollBarPolicy.ScrollBarAlwaysOff if zoom == 0
                  else Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.scroll.setHorizontalScrollBarPolicy(policy)
        self.scroll.setVerticalScrollBarPolicy(policy)
        self.render()

    def render(self):
        if self.qimage is None:
            return
        w, h = self.qimage.width(), self.qimage.height()
        if self.zoom == 0:
            view = self.scroll.viewport().size()
            scale = fit_scale(view.width() - 6, view.height() - 6, w, h)
        else:
            scale = self.zoom
        mode = (Qt.TransformationMode.FastTransformation if scale >= 1
                else Qt.TransformationMode.SmoothTransformation)
        scaled = self.qimage.scaled(
            max(1, round(w * scale)), max(1, round(h * scale)),
            Qt.AspectRatioMode.IgnoreAspectRatio, mode)
        self.label.setPixmap(QPixmap.fromImage(scaled))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.zoom == 0:
            self.render()


def pack_chunk_header(frame_id, index, count, payload_len):
    """The 8 header bytes, big-endian (network order), as in docs/protocol.md."""
    return struct.pack(">HHHH", frame_id, index, count, payload_len)


def split_into_packets(data, frame_id, chunk=IMG_CHUNK):
    """Cut an image into UDP payloads: header + up to `chunk` bytes each."""
    count = (len(data) + chunk - 1) // chunk
    if count == 0 or count > 0xFFFF:
        raise ValueError("image size not supported")
    packets = []
    for index in range(count):
        part = data[index * chunk:(index + 1) * chunk]
        packets.append(pack_chunk_header(frame_id & 0xFFFF, index, count, len(part)) + part)
    return packets


def parse_chunk_packet(packet):
    """(frame_id, index, count, payload) or None when the packet is malformed.

    Same checks as the firmware: length >= 8, payload_len == length - 8, index < count.
    """
    if len(packet) < IMG_HEADER:
        return None
    frame_id, index, count, payload_len = struct.unpack(">HHHH", packet[:IMG_HEADER])
    if payload_len != len(packet) - IMG_HEADER or count == 0 or index >= count:
        return None
    return frame_id, index, count, packet[IMG_HEADER:]


class FrameAssembler:
    """Collects the chunks of one frame (any order, duplicates ignored)."""

    def __init__(self, frame_id=None):
        self.frame_id = frame_id
        self.count = None
        self.chunks = {}

    def add(self, frame_id, index, count, payload):
        """Returns "ok", "dup" (already have it), "stale" (other frame) or "bad"."""
        if self.frame_id is None:
            self.frame_id = frame_id
        if frame_id != self.frame_id:
            return "stale"
        if self.count is None:
            self.count = count
        elif count != self.count:
            return "bad"
        if index in self.chunks:
            return "dup"
        self.chunks[index] = payload
        return "ok"

    @property
    def complete(self):
        return self.count is not None and len(self.chunks) == self.count

    def missing(self):
        if self.count is None:
            return []
        return [i for i in range(self.count) if i not in self.chunks]

    def assemble(self):
        return b"".join(self.chunks[i] for i in range(self.count))


def add_constant_saturated(data, value):
    """What the board should do to every pixel: add `value`, clamp at 255."""
    if value == 0:
        return bytes(data)
    return bytes(data).translate(bytes(min(255, i + value) for i in range(256)))


def compare_frames(got, expected, original=None, add=None):
    """(ok, message) comparing the image that came back with the expected processed one.

    The board changes the pixels on purpose, so "different from the original" is normal.
    What is checked is whether the result equals the expected one (original + add, capped at 255).
    """
    rule = "" if add is None else (
        "identical to the original" if add == 0 else f"original + {add}, capped at 255")
    if len(got) != len(expected):
        return False, f"size differs: got {len(got)} B, expected {len(expected)} B"
    bad = [i for i, (a, b) in enumerate(zip(got, expected)) if a != b]
    if not bad:
        if add is None:
            return True, "image matches the expected result"
        return True, f"image matches the expected result ({rule})"
    first = bad[0]
    detail = f"got {got[first]}, expected {expected[first]}"
    if original is not None:
        detail += f" from original {original[first]}"
    where = f" ({rule})" if rule else ""
    return False, (f"{len(bad)} of {len(got)} pixels do not match the expected result{where}; "
                   f"first at index {first}: {detail}")


def percentile(ascending, fraction):
    """Nearest-rank percentile of an ascending list (fraction 0..1); None if the list is empty."""
    if not ascending:
        return None
    rank = max(1, math.ceil(fraction * len(ascending)))
    return ascending[rank - 1]


def latency_stats(values):
    """n / min / median / mean / p95 / max of a list of numbers, or None if there are none."""
    if not values:
        return None
    ordered = sorted(values)
    return {"n": len(ordered), "min": ordered[0], "median": statistics.median(ordered),
            "mean": statistics.fmean(ordered), "p95": percentile(ordered, 0.95), "max": ordered[-1]}


def format_stats(label, stats, unit="ms", digits=2):
    if stats is None:
        return f"{label}: no data"
    f = f"{{:.{digits}f}}"
    parts = "  ".join(f"{name} {f.format(stats[name])}" for name in ("min", "median", "mean", "p95", "max"))
    return f"{label}: {parts} {unit}  (n={stats['n']})"


def bench_summary_text(rows, rtts, info):
    """Multi-line summary of a benchmark: rows = one dict per run, rtts = per-chunk round trips in ms."""
    complete = [r for r in rows if r["complete"]]
    wrong = [r for r in complete if not r["match"]]
    incomplete = len(rows) - len(complete)
    frame_ms = [r["frame_ms"] for r in complete if r["frame_ms"] is not None]
    kbps = [info["bytes"] / 1024.0 / (ms / 1000.0) for ms in frame_ms if ms > 0]
    lines = [
        f"{len(rows)} runs, {info['width']}x{info['height']} ({info['bytes']} B, {info['chunks']} chunks), "
        f"chunk pause {info['pause_ms']} ms, expected add {info['add']}",
        f"Frames: {len(complete) - len(wrong)} OK, {len(wrong)} wrong pixels, {incomplete} incomplete",
        format_stats("Frame time (first chunk sent to last reply received)", latency_stats(frame_ms), "ms", 1),
        format_stats("Chunk round trip (chunk sent to its reply received)", latency_stats(rtts), "ms", 2),
        format_stats("Image throughput", latency_stats(kbps), "KB/s", 0),
    ]
    return "\n".join(lines)


BENCH_FIELDS = ["run", "complete", "match", "frame_ms", "send_ms", "chunks_received",
                "chunks_expected", "rtt_min_ms", "rtt_median_ms", "rtt_max_ms"]


def write_bench_csv(path, rows):
    """One line per run; empty cells where a value does not exist."""
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=BENCH_FIELDS, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({k: ("" if row.get(k) is None else row[k]) for k in BENCH_FIELDS})


def qimage_to_gray_bytes(image):
    """Pixels of a QImage as 8-bit grayscale bytes, row by row, without line padding."""
    gray = image.convertToFormat(QImage.Format.Format_Grayscale8)
    width, height, stride = gray.width(), gray.height(), gray.bytesPerLine()
    bits = gray.constBits()
    raw = bytes(bits) if not hasattr(bits, "asstring") else bits.asstring(gray.sizeInBytes())
    return b"".join(raw[y * stride:y * stride + width] for y in range(height))


def rx_line_color(line):
    """Color of a received line in the log: errors red, OK green, rest normal."""
    upper = line.lstrip().upper()
    if upper.startswith("ERR"):
        return COLOR_BAD
    if upper.startswith("OK"):
        return COLOR_BOARD
    return COLOR_RX


class HistoryLineEdit(QLineEdit):
    """QLineEdit that recalls previously sent commands with Up / Down."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.history = []
        self.pos = 0          # == len(history) means "the line being typed"

    def remember(self, text):
        if text and (not self.history or self.history[-1] != text):
            self.history.append(text)
        self.pos = len(self.history)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Up and self.history:
            self.pos = max(0, self.pos - 1)
            self.setText(self.history[self.pos])
        elif event.key() == Qt.Key.Key_Down and self.history:
            self.pos = min(len(self.history), self.pos + 1)
            self.setText(self.history[self.pos] if self.pos < len(self.history) else "")
        else:
            super().keyPressEvent(event)


class PingStats:
    """Counters and history for one direction. RTT in ms, None = timeout."""

    def __init__(self, history=HISTORY):
        self.history = deque(maxlen=history)
        self.reset()

    def reset(self):
        self.received = 0
        self.lost = 0
        self.total_rtt = 0.0
        self.last = None
        self.min_rtt = None
        self.max_rtt = None
        self.history.clear()

    def add_reply(self, rtt):
        self.received += 1
        self.total_rtt += rtt
        self.last = rtt
        self.min_rtt = rtt if self.min_rtt is None else min(self.min_rtt, rtt)
        self.max_rtt = rtt if self.max_rtt is None else max(self.max_rtt, rtt)
        self.history.append(rtt)

    def add_timeout(self):
        self.lost += 1
        self.last = None
        self.history.append(None)

    @property
    def sent(self):
        return self.received + self.lost

    @property
    def loss_percent(self):
        return 100.0 * self.lost / self.sent if self.sent else 0.0

    @property
    def avg_rtt(self):
        return self.total_rtt / self.received if self.received else None


# --------------------------------------------------------------------------
# Widgets
# --------------------------------------------------------------------------
class RttPlot(QWidget):
    """Small live plot of the last HISTORY RTT samples (red bars = timeouts)."""

    def __init__(self, stats, color):
        super().__init__()
        self.stats = stats
        self.color = QColor(color)
        self.setMinimumHeight(150)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        w, h = self.width(), self.height()
        left, right, top, bottom = 46, 12, 12, 24
        pw, ph = w - left - right, h - top - bottom
        painter.fillRect(0, 0, w, h, QColor("#10141C"))
        if pw <= 0 or ph <= 0:
            painter.end()
            return

        data = list(self.stats.history)
        values = [v for v in data if v is not None]
        y_max = max(2.0, (max(values) if values else 0.0) * 1.25)

        painter.setFont(QFont("Segoe UI", 8))
        fm = painter.fontMetrics()

        # grid + y labels
        for i in range(5):
            y = top + ph * i / 4
            painter.setPen(QPen(QColor("#252D3A"), 1))
            painter.drawLine(QPointF(left, y), QPointF(w - right, y))
            value = y_max * (1 - i / 4)
            label = f"{value:.1f}" if y_max < 10 else f"{value:.0f}"
            painter.setPen(QColor(COLOR_MUTED))
            painter.drawText(
                QPointF(left - 6 - fm.horizontalAdvance(label), y + fm.ascent() / 2 - 1),
                label,
            )
        painter.setPen(QColor(COLOR_MUTED))
        painter.drawText(QPointF(left, h - 6), f"RTT in ms  -  last {HISTORY} samples")

        n = len(data)
        if n == 0:
            painter.end()
            return

        def x_of(i):
            # newest sample sits at the right edge
            return left + pw * (HISTORY - n + i) / max(HISTORY - 1, 1)

        def y_of(v):
            return top + ph * (1 - v / y_max)

        # timeouts
        bad = QColor(COLOR_BAD)
        bad.setAlpha(150)
        painter.setPen(QPen(bad, 2))
        for i, v in enumerate(data):
            if v is None:
                x = x_of(i)
                painter.drawLine(QPointF(x, top), QPointF(x, top + ph))

        # RTT line (broken at timeouts)
        painter.setPen(QPen(self.color, 2))
        painter.setBrush(self.color)
        prev = None
        for i, v in enumerate(data):
            if v is None:
                prev = None
                continue
            point = QPointF(x_of(i), y_of(v))
            if prev is not None:
                painter.drawLine(prev, point)
            painter.drawEllipse(point, 2.5, 2.5)
            prev = point
        painter.end()


class PingPanel(QGroupBox):
    """Big RTT readout + statistics + plot for one direction."""

    FIELDS = [
        ("sent", "SENT"), ("received", "RECEIVED"), ("loss", "LOSS"),
        ("min", "MIN"), ("avg", "AVG"), ("max", "MAX"),
    ]

    def __init__(self, title, color):
        super().__init__(title)
        self.color = color
        self.stats = PingStats()

        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        self.big = QLabel()
        self.big.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.state = QLabel()
        self.state.setAlignment(Qt.AlignmentFlag.AlignCenter)

        grid = QGridLayout()
        self.values = {}
        for i, (key, caption) in enumerate(self.FIELDS):
            cap = QLabel(caption)
            cap.setStyleSheet(f"color: {COLOR_MUTED}; font-size: 8pt;")
            val = QLabel("-")
            val.setStyleSheet("font-size: 13pt; font-weight: bold;")
            grid.addWidget(cap, (i // 3) * 2, i % 3)
            grid.addWidget(val, (i // 3) * 2 + 1, i % 3)
            self.values[key] = val

        self.plot = RttPlot(self.stats, color)

        layout.addWidget(self.big)
        layout.addWidget(self.state)
        layout.addLayout(grid)
        layout.addWidget(self.plot, 1)

        self.reset()

    def set_big(self, text, color):
        self.big.setText(text)
        self.big.setStyleSheet(f"font-size: 30pt; font-weight: bold; color: {color};")

    def add_reply(self, rtt, seq=None):
        self.stats.add_reply(rtt)
        self.set_big(f"{rtt:.1f} ms", self.color)
        tag = f"seq {seq}" if seq is not None else "reply"
        self.state.setText(f"{tag}  -  {datetime.now():%H:%M:%S}")
        self.state.setStyleSheet(f"color: {COLOR_MUTED};")
        self.refresh()

    def add_timeout(self, seq=None):
        self.stats.add_timeout()
        self.set_big("TIMEOUT", COLOR_BAD)
        tag = f"seq {seq}" if seq is not None else "no reply"
        self.state.setText(f"{tag}  -  {datetime.now():%H:%M:%S}")
        self.state.setStyleSheet(f"color: {COLOR_BAD};")
        self.refresh()

    def reset(self):
        self.stats.reset()
        self.set_big("- ms", "#737B89")
        self.state.setText("waiting for data")
        self.state.setStyleSheet(f"color: {COLOR_MUTED};")
        self.refresh()

    def refresh(self):
        s = self.stats

        def ms(v):
            return "-" if v is None else f"{v:.1f} ms"

        self.values["sent"].setText(str(s.sent))
        self.values["received"].setText(str(s.received))
        self.values["loss"].setText(f"{s.loss_percent:.0f} %")
        self.values["loss"].setStyleSheet(
            "font-size: 13pt; font-weight: bold;"
            + (f" color: {COLOR_BAD};" if s.lost else "")
        )
        self.values["min"].setText(ms(s.min_rtt))
        self.values["avg"].setText(ms(s.avg_rtt))
        self.values["max"].setText(ms(s.max_rtt))
        self.plot.update()


# --------------------------------------------------------------------------
# Main window
# --------------------------------------------------------------------------
class EthernetMonitorApp(QMainWindow):

    def __init__(self):
        super().__init__()

        self.setWindowTitle("STM32 Ethernet Monitor")
        self.resize(1100, 900)
        self.setMinimumSize(700, 500)

        self.serial_port = None
        self.rx_buffer = ""
        self.last_rx_time = 0.0

        self.pc_process = None
        self.pc_running = False

        # UDP: one socket, bound to UDP_PC_PORT, receives the board's packets and
        # also sends the PC's packets to the board.
        self.udp_socket = QUdpSocket(self)

        # Image transfer test (second UDP socket, on the image port)
        self.img_socket = QUdpSocket(self)
        self.img_source = None          # the image opened by the user
        self.img_frame_id = 0
        self.img_assembler = None       # collects the chunks coming back
        self.img_expected_id = None     # frame id we expect (None: board-initiated frame)
        self.img_expected = None        # bytes we expect back (None: no comparison)
        self.img_sent = None            # the original bytes we sent
        self.img_add = 0                # constant the board should add
        self.img_size = None            # (w, h) of the frame we sent
        self.img_tx_packets = []
        self.img_tx_next = 0
        self.img_tx_failed = 0
        self.img_t0 = None
        self.img_ignored = 0            # stale / malformed packets
        self.img_tx_times = {}          # chunk index -> when it was sent (perf_counter)
        self.img_rx_times = {}          # chunk index -> when its reply arrived
        self.img_send_done = None       # when the last chunk was sent
        self.bench_active = False
        self.bench_total = 0
        self.bench_rows = []            # one dict per run
        self.bench_rtts = []            # every chunk round trip, in ms
        self.bench_info = {}
        self.img_tx_timer = QTimer(self)
        self.img_tx_timer.setTimerType(Qt.TimerType.PreciseTimer)   # a coarse timer can fire only every ~15 ms on Windows
        self.img_tx_timer.timeout.connect(self.send_next_img_chunk)
        self.img_rx_timer = QTimer(self)
        self.img_rx_timer.setSingleShot(True)
        self.img_rx_timer.timeout.connect(self.img_receive_timeout)

        self.setup_ui()
        self.refresh_ports()
        self.set_connected(False)

        self.start_udp_listener()
        self.start_img_listener()

        # Poll incoming UART data
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.read_serial)
        self.timer.start(30)

        # PC -> board ping, once per second
        self.pc_timer = QTimer(self)
        self.pc_timer.timeout.connect(self.run_pc_ping)

    # ---------------------------------------------------------------- UI
    def setup_ui(self):

        self.setStyleSheet("""
            QMainWindow { background-color: #151922; }
            QSplitter::handle { background-color: #2A3140; border-radius: 3px; margin: 2px; }
            QSplitter::handle:hover { background-color: #4B5878; }
            QWidget {
                color: #E8ECF2;
                font-family: Segoe UI;
                font-size: 10pt;
            }
            QGroupBox {
                border: 1px solid #343B49;
                border-radius: 10px;
                margin-top: 12px;
                padding: 15px;
                font-weight: bold;
            }
            QGroupBox::title {
                subcontrol-origin: margin;
                left: 12px;
                padding: 0 5px;
            }
            QPushButton {
                background-color: #30394A;
                border: none;
                border-radius: 7px;
                padding: 9px 14px;
                font-weight: bold;
            }
            QPushButton:hover { background-color: #43516A; }
            QPushButton:disabled {
                background-color: #252B36;
                color: #737B89;
            }
            QComboBox, QLineEdit {
                background-color: #252D3A;
                padding: 8px;
                border-radius: 6px;
            }
            QTextEdit {
                background-color: #10141C;
                border: 1px solid #343B49;
                border-radius: 7px;
                font-family: Consolas;
            }
            QTabWidget::pane {
                border: 1px solid #343B49;
                border-radius: 7px;
            }
            QTabBar::tab {
                background-color: #252B36;
                padding: 8px 18px;
                margin-right: 2px;
                border-top-left-radius: 6px;
                border-top-right-radius: 6px;
            }
            QTabBar::tab:selected { background-color: #30394A; }
        """)

        central = QWidget()
        self.setCentralWidget(central)

        main_layout = QVBoxLayout(central)
        main_layout.setSpacing(14)
        main_layout.setContentsMargins(25, 20, 25, 20)

        # Header
        title = QLabel("STM32 Ethernet Monitor")
        title.setStyleSheet("font-size: 23pt; font-weight: bold;")
        subtitle = QLabel("Nucleo-F767ZI  |  lwIP  |  ICMP ping in both directions")
        subtitle.setStyleSheet(f"color: {COLOR_MUTED};")
        main_layout.addWidget(title)
        main_layout.addWidget(subtitle)

        # Connection
        connection_box = QGroupBox("DEVICE CONNECTION (UART)")
        connection_layout = QHBoxLayout(connection_box)

        self.port_combo = QComboBox()
        self.refresh_button = QPushButton("Refresh")
        self.refresh_button.clicked.connect(self.refresh_ports)
        self.connect_button = QPushButton("Connect")
        self.connect_button.clicked.connect(self.connect_serial)
        self.disconnect_button = QPushButton("Disconnect")
        self.disconnect_button.clicked.connect(self.disconnect_serial)
        self.connection_status = QLabel("● Disconnected")
        self.connection_status.setStyleSheet(f"color: {COLOR_BAD};")

        connection_layout.addWidget(QLabel("Serial Port:"))
        connection_layout.addWidget(self.port_combo, 1)
        connection_layout.addWidget(self.refresh_button)
        connection_layout.addWidget(self.connect_button)
        connection_layout.addWidget(self.disconnect_button)
        connection_layout.addWidget(self.connection_status)
        main_layout.addWidget(connection_box)

        # Ping control
        control_box = QGroupBox("PING CONTROL")
        control = QGridLayout(control_box)

        self.start_board_button = QPushButton("▶  Start board ping")
        self.start_board_button.setToolTip(f"Sends '{CMD_BOARD_PING_START}': firmware starts pinging the PC")
        self.start_board_button.clicked.connect(lambda: self.send_command(CMD_BOARD_PING_START))
        self.stop_board_button = QPushButton("■  Stop board ping")
        self.stop_board_button.setToolTip(f"Sends '{CMD_BOARD_PING_STOP}': firmware stops pinging")
        self.stop_board_button.clicked.connect(lambda: self.send_command(CMD_BOARD_PING_STOP))
        self.led_state = None          # None = unknown, "ON" or "OFF" (confirmed by the board)
        self.led_indicator = QLabel()
        self.led_button = QPushButton("Turn LED ON")
        self.led_button.setToolTip("Sends LED ON or LED OFF (the opposite of the last confirmed state)")
        self.led_button.clicked.connect(self.toggle_led)
        self.update_led(None)

        board_label = QLabel("Board → PC")
        board_label.setStyleSheet(f"color: {COLOR_BOARD}; font-weight: bold;")
        control.addWidget(board_label, 0, 0)
        control.addWidget(self.start_board_button, 0, 1)
        control.addWidget(self.stop_board_button, 0, 2)

        # UDP, one row per direction (same idea as the two ping rows)
        self.udp_send_button = QPushButton("Ask board to send UDP packet")
        self.udp_send_button.setToolTip(
            f"Sends '{CMD_UDP_SEND}' over the UART; the board then sends a UDP packet "
            f"to the PC (port {UDP_PC_PORT})")
        self.udp_send_button.clicked.connect(lambda: self.send_command(CMD_UDP_SEND))
        self.udp_status = QLabel()

        self.udp_payload_edit = QLineEdit(DEFAULT_UDP_PAYLOAD)
        self.udp_payload_edit.setToolTip('Text, or bytes as "hex: 01 02 ff"')
        self.udp_payload_edit.returnPressed.connect(self.send_udp_to_board)
        self.udp_to_board_button = QPushButton("Send UDP to board")
        self.udp_to_board_button.setToolTip(f"Sends the payload to the board IP, port {UDP_BOARD_PORT}")
        self.udp_to_board_button.clicked.connect(self.send_udp_to_board)

        led_label = QLabel("LED")
        led_label.setStyleSheet("font-weight: bold;")
        control.addWidget(led_label, 2, 0)
        control.addWidget(self.led_button, 2, 1)
        control.addWidget(self.led_indicator, 2, 2)

        udp_board_label = QLabel("UDP Board → PC")
        udp_board_label.setStyleSheet(f"color: {COLOR_BOARD}; font-weight: bold;")
        control.addWidget(udp_board_label, 3, 0)
        control.addWidget(self.udp_send_button, 3, 1, 1, 2)
        control.addWidget(self.udp_status, 3, 3, 1, 2)

        udp_pc_label = QLabel("UDP PC → Board")
        udp_pc_label.setStyleSheet(f"color: {COLOR_PC}; font-weight: bold;")
        control.addWidget(udp_pc_label, 4, 0)
        control.addWidget(self.udp_payload_edit, 4, 1)
        control.addWidget(self.udp_to_board_button, 4, 2)

        self.ip_edit = QLineEdit(DEFAULT_BOARD_IP)
        self.ip_edit.setPlaceholderText("board IP")
        self.start_pc_button = QPushButton("▶  Start PC ping")
        self.start_pc_button.clicked.connect(self.start_pc_ping)
        self.stop_pc_button = QPushButton("■  Stop PC ping")
        self.stop_pc_button.clicked.connect(self.stop_pc_ping)
        self.stop_pc_button.setEnabled(False)
        self.reset_button = QPushButton("Reset statistics")
        self.reset_button.clicked.connect(self.reset_stats)

        pc_label = QLabel("PC → Board")
        pc_label.setStyleSheet(f"color: {COLOR_PC}; font-weight: bold;")
        control.addWidget(pc_label, 1, 0)
        control.addWidget(self.ip_edit, 1, 1)
        control.addWidget(self.start_pc_button, 1, 2)
        control.addWidget(self.stop_pc_button, 1, 3)
        control.addWidget(self.reset_button, 1, 4)
        control.setColumnStretch(4, 1)
        # control box and the ping panels form the top part of the splitter (see below)
        top_widget = QWidget()
        top_layout = QVBoxLayout(top_widget)
        top_layout.setContentsMargins(0, 0, 0, 0)
        top_layout.setSpacing(14)
        top_layout.addWidget(control_box)

        # The two panels
        panels = QHBoxLayout()
        self.board_panel = PingPanel("BOARD → PC   (measured by the firmware)", COLOR_BOARD)
        self.pc_panel = PingPanel("PC → BOARD   (measured by the PC)", COLOR_PC)
        panels.addWidget(self.board_panel)
        panels.addWidget(self.pc_panel)
        top_layout.addLayout(panels, 1)

        # Tabs: UART log + (future) image viewer
        self.tabs = QTabWidget()

        log_tab = QWidget()
        log_layout = QVBoxLayout(log_tab)
        self.log = QTextEdit()
        self.log.setReadOnly(True)
        self.log.document().setMaximumBlockCount(2000)
        clear_button = QPushButton("Clear Log")
        clear_button.clicked.connect(self.log.clear)

        # Command line: type a command, Enter sends it with "\n" appended
        self.cmd_edit = HistoryLineEdit()
        self.cmd_edit.setPlaceholderText("Command, e.g. LED ON   (Enter = send, Up/Down = history)")
        self.cmd_edit.returnPressed.connect(self.send_typed_command)
        self.cmd_send_button = QPushButton("Send")
        self.cmd_send_button.clicked.connect(self.send_typed_command)
        cmd_row = QHBoxLayout()
        cmd_row.addWidget(self.cmd_edit, 1)
        cmd_row.addWidget(self.cmd_send_button)
        cmd_row.addWidget(clear_button)

        log_layout.addWidget(self.log)
        log_layout.addLayout(cmd_row)
        self.tabs.addTab(log_tab, "UART Log")

        # Image viewer: original (PC) next to processed (from the board), shared zoom
        self.viewer_tab = QWidget()
        viewer_layout = QVBoxLayout(self.viewer_tab)
        bar = QHBoxLayout()
        self.open_image_button = QPushButton("Open image…")
        self.open_image_button.setToolTip("PNG / JPG / BMP, or a raw 8-bit grayscale file (.raw / .bin)")
        self.open_image_button.clicked.connect(self.open_image_file)
        self.zoom_combo = QComboBox()
        for label, factor in ZOOM_CHOICES:
            self.zoom_combo.addItem(label, factor)
        self.zoom_combo.currentIndexChanged.connect(self.apply_zoom)
        self.maximize_button = QPushButton("⛶  Maximize viewer")
        self.maximize_button.setToolTip("Hide the ping section to give the images the whole window")
        self.maximize_button.setCheckable(True)
        self.maximize_button.toggled.connect(self.toggle_maximize_viewer)
        bar.addWidget(self.open_image_button)
        bar.addWidget(QLabel("Zoom:"))
        bar.addWidget(self.zoom_combo)
        bar.addStretch(1)
        bar.addWidget(self.maximize_button)
        viewer_layout.addLayout(bar)

        # UDP image test: PC -> board (and back), or ask the board to send its image
        bar2 = QHBoxLayout()
        self.img_send_button = QPushButton("Send image to board")
        self.img_send_button.setToolTip(
            f"Cuts the ORIGINAL image into {IMG_CHUNK}-byte chunks and sends them to the "
            f"board, UDP port {IMG_BOARD_PORT}. The board's chunks are expected on port {IMG_PC_PORT}.")
        self.img_send_button.clicked.connect(self.send_image_to_board)
        self.img_size_combo = QComboBox()
        for label, size in IMG_SIZES:
            self.img_size_combo.addItem(label, size)
        self.img_size_combo.setToolTip("The image is scaled to this size before sending")
        self.img_delay_spin = QSpinBox()
        self.img_delay_spin.setRange(0, 50)
        self.img_delay_spin.setValue(1)
        self.img_delay_spin.setSuffix(" ms")
        self.img_delay_spin.setToolTip("Pause between two chunks (0 = as fast as the app can)")
        self.img_add_spin = QSpinBox()
        self.img_add_spin.setRange(0, 255)
        self.img_add_spin.setToolTip("Expected processing on the board: add this constant to every "
                                     "pixel, clamped at 255. 0 = the board just echoes the image.")
        bar2.addWidget(self.img_send_button)
        bar2.addWidget(self.img_size_combo)
        bar2.addWidget(QLabel("Chunk pause:"))
        bar2.addWidget(self.img_delay_spin)
        bar2.addWidget(QLabel("Expected: add"))
        bar2.addWidget(self.img_add_spin)
        bar2.addStretch(1)
        self.img_ask_button = QPushButton("Ask board to send its image")
        self.img_ask_button.setToolTip(f"UART command '{CMD_IMG_SEND}'")
        self.img_ask_button.clicked.connect(self.ask_board_image)
        self.img_status_button = QPushButton("Board image status")
        self.img_status_button.setToolTip(f"UART command '{CMD_IMG_STATUS}'")
        self.img_status_button.clicked.connect(lambda: self.send_command(CMD_IMG_STATUS))
        bar2.addWidget(self.img_ask_button)
        bar2.addWidget(self.img_status_button)
        viewer_layout.addLayout(bar2)

        # Benchmark: repeat the image round trip and measure it
        bar3 = QHBoxLayout()
        self.bench_runs_spin = QSpinBox()
        self.bench_runs_spin.setRange(1, 1000)
        self.bench_runs_spin.setValue(20)
        self.bench_runs_spin.setSuffix(" runs")
        self.bench_button = QPushButton("Run benchmark")
        self.bench_button.setToolTip(
            "Sends the image to the board again and again with the current size, chunk pause and "
            "expected add. Measures the frame time and every chunk's round trip, and saves a CSV "
            f"file in the '{BENCH_DIR_NAME}' folder next to the app.")
        self.bench_button.clicked.connect(self.toggle_benchmark)
        bar3.addWidget(QLabel("Benchmark:"))
        bar3.addWidget(self.bench_runs_spin)
        bar3.addWidget(self.bench_button)
        bar3.addStretch(1)
        viewer_layout.addLayout(bar3)

        self.img_result = QLabel("")
        self.img_result.setWordWrap(True)
        viewer_layout.addWidget(self.img_result)

        self.pane_splitter = QSplitter(Qt.Orientation.Horizontal)
        self.pane_splitter.setHandleWidth(10)
        self.original_pane = ImagePane("ORIGINAL (PC)", COLOR_PC)
        self.processed_pane = ImagePane("PROCESSED (from the board)", COLOR_BOARD)
        self.processed_pane.clear("Nothing received yet.")
        self.original_pane.clear("Open an image to start.")
        self.pane_splitter.addWidget(self.original_pane)
        self.pane_splitter.addWidget(self.processed_pane)
        viewer_layout.addWidget(self.pane_splitter, 1)
        self.tabs.addTab(self.viewer_tab, "Image Viewer")

        # Drag the handle between the monitoring part and the tabs to resize them.
        self.splitter = QSplitter(Qt.Orientation.Vertical)
        self.splitter.setChildrenCollapsible(True)
        self.splitter.setHandleWidth(10)
        self.splitter.addWidget(top_widget)
        self.splitter.addWidget(self.tabs)
        self.splitter.setStretchFactor(0, 1)
        self.splitter.setStretchFactor(1, 1)
        self.top_widget = top_widget
        self.saved_split = None
        main_layout.addWidget(self.splitter, 1)

    def set_connected(self, connected):
        self.connect_button.setEnabled(not connected)
        self.disconnect_button.setEnabled(connected)
        self.refresh_button.setEnabled(not connected)
        self.port_combo.setEnabled(not connected)
        self.start_board_button.setEnabled(connected)
        self.stop_board_button.setEnabled(connected)
        self.led_button.setEnabled(connected)
        self.udp_send_button.setEnabled(connected)
        self.img_ask_button.setEnabled(connected)
        self.img_status_button.setEnabled(connected)
        self.cmd_edit.setEnabled(connected)
        self.cmd_send_button.setEnabled(connected)

    # ------------------------------------------------------------ logging
    def log_line(self, text, color=COLOR_MUTED, tag=""):
        """Append one line: grey timestamp, optional tag, then the text in `color`."""
        stamp = f"{datetime.now():%H:%M:%S}"
        self.log.append(
            f'<span style="color:{COLOR_MUTED}">{stamp}&nbsp;&nbsp;{html.escape(tag)}</span>'
            f'<span style="color:{color}">{html.escape(text)}</span>'
        )

    # ------------------------------------------------------------- serial
    def refresh_ports(self):
        self.port_combo.clear()
        for port in serial.tools.list_ports.comports():
            self.port_combo.addItem(f"{port.device} - {port.description}", port.device)

    def connect_serial(self):
        port = self.port_combo.currentData()
        if not port:
            self.log_line("No serial port selected.")
            return

        try:
            self.serial_port = serial.Serial(
                port=port, baudrate=BAUDRATE, timeout=0, write_timeout=0
            )
        except serial.SerialException as error:
            self.log_line(f"Connection error: {error}")
            return

        self.rx_buffer = ""
        self.connection_status.setText(f"● Connected to {port}")
        self.connection_status.setStyleSheet("color: #34D399;")
        self.set_connected(True)
        self.log_line(f"Connected to {port}")

    def disconnect_serial(self):
        was_open = bool(self.serial_port and self.serial_port.is_open)
        if was_open:
            self.serial_port.close()
        self.serial_port = None
        self.rx_buffer = ""

        self.connection_status.setText("● Disconnected")
        self.connection_status.setStyleSheet(f"color: {COLOR_BAD};")
        self.set_connected(False)
        self.update_led(None)
        if was_open:
            self.log_line("Disconnected.")

    def send_command(self, command):
        """Send one command line (the "\\n" terminator is added here)."""
        command = command.strip()
        if not command:
            return False
        if not (self.serial_port and self.serial_port.is_open):
            self.log_line("Not connected.", COLOR_WARN)
            return False
        try:
            self.serial_port.write((command + "\n").encode("ascii", errors="replace"))
        except serial.SerialException as error:
            self.log_line(f"TX error: {error}", COLOR_BAD)
            return False
        self.log_line(command, COLOR_TX, tag="UART TX →  ")
        return True

    def send_typed_command(self):
        text = self.cmd_edit.text().strip()
        if not text:
            return
        if self.send_command(text):
            self.cmd_edit.remember(text)
            self.cmd_edit.clear()

    def read_serial(self):
        if not (self.serial_port and self.serial_port.is_open):
            return

        try:
            data = self.serial_port.read(self.serial_port.in_waiting)
        except serial.SerialException as error:
            self.log_line(f"RX error: {error}")
            return

        now = time.monotonic()

        if data:
            self.rx_buffer += data.decode("ascii", errors="replace")
            self.last_rx_time = now
            # complete lines
            while "\n" in self.rx_buffer:
                line, self.rx_buffer = self.rx_buffer.split("\n", 1)
                line = line.strip()
                if line:
                    self.handle_line(line)
        elif self.rx_buffer and now - self.last_rx_time > RX_FLUSH_S:
            # firmware message without a trailing newline: treat as a line
            line = self.rx_buffer.strip()
            self.rx_buffer = ""
            if line:
                self.handle_line(line)

    def handle_line(self, line):
        self.log_line(line, rx_line_color(line), tag="UART RX ←  ")

        event = parse_board_line(line)
        if event is None:
            return

        if event[0] == "reply":
            _, seq, rtt = event
            self.board_panel.add_reply(rtt, seq)
        elif event[0] == "timeout":
            self.board_panel.add_timeout(event[1])
        elif event[0] == "led":
            self.update_led(event[1])

    def update_led(self, state):
        """state: "ON", "OFF" or None (unknown)."""
        self.led_state = state
        if state == "ON":
            text, color = "● LED: ON", COLOR_LED_ON
            self.led_button.setText("Turn LED OFF")
        elif state == "OFF":
            text, color = "● LED: OFF", COLOR_LED_OFF
            self.led_button.setText("Turn LED ON")
        else:
            text, color = "● LED: UNKNOWN", COLOR_WARN
            self.led_button.setText("Turn LED ON")
        self.led_indicator.setText(text)
        self.led_indicator.setStyleSheet(f"color: {color}; font-weight: bold;")

    def toggle_led(self):
        """Ask for the opposite of the last state the board confirmed."""
        self.send_command(CMD_LED_OFF if self.led_state == "ON" else CMD_LED_ON)

    # ---------------------------------------------------------------- UDP
    def start_udp_listener(self):
        if self.udp_socket.bind(QHostAddress.SpecialAddress.AnyIPv4, UDP_PC_PORT):
            self.udp_socket.readyRead.connect(self.read_udp)
            self.udp_status.setText(f"● listening on UDP {UDP_PC_PORT}")
            self.udp_status.setStyleSheet(f"color: {COLOR_LED_ON};")
        else:
            self.udp_status.setText(f"● UDP {UDP_PC_PORT} unavailable")
            self.udp_status.setStyleSheet(f"color: {COLOR_BAD};")
            self.log_line(
                f"Cannot listen on UDP port {UDP_PC_PORT}: {self.udp_socket.errorString()} "
                "(is another program using it?)", COLOR_BAD)

    def read_udp(self):
        while self.udp_socket.hasPendingDatagrams():
            datagram = self.udp_socket.receiveDatagram()
            sender = datagram.senderAddress().toString()
            if sender.startswith("::ffff:"):
                sender = sender[7:]
            self.log_line(
                f"{format_payload(bytes(datagram.data()))}   from {sender}:{datagram.senderPort()}",
                COLOR_BOARD, tag="UDP RX ←  ")

    def send_udp_to_board(self):
        ip = self.ip_edit.text().strip()
        if not ip:
            self.log_line("Enter the board IP first.", COLOR_WARN)
            return
        try:
            payload = parse_udp_payload(self.udp_payload_edit.text())
        except ValueError:
            self.log_line('Bad payload. Use text, or hex like "hex: 01 02 ff".', COLOR_WARN)
            return
        if not payload:
            self.log_line("Payload is empty.", COLOR_WARN)
            return
        sent = self.udp_socket.writeDatagram(payload, QHostAddress(ip), UDP_BOARD_PORT)
        if sent == len(payload):
            self.log_line(f"{format_payload(payload)}   to {ip}:{UDP_BOARD_PORT}",
                          COLOR_TX, tag="UDP TX →  ")
        else:
            self.log_line(f"UDP send failed: {self.udp_socket.errorString()}", COLOR_BAD)

    # ------------------------------------------------- image transfer over UDP
    def set_img_result(self, text, color=COLOR_MUTED):
        self.img_result.setText(text)
        self.img_result.setStyleSheet(f"color: {color}; font-weight: bold;")

    def start_img_listener(self):
        if self.img_socket.bind(QHostAddress.SpecialAddress.AnyIPv4, IMG_PC_PORT):
            self.img_socket.readyRead.connect(self.read_img_udp)
        else:
            self.set_img_result(
                f"Cannot listen on UDP port {IMG_PC_PORT}: {self.img_socket.errorString()}", COLOR_BAD)

    def ask_board_image(self):
        """Ask the board for the image it stores. The frame id is chosen by the board, so
        forget the state of any transfer that the PC started."""
        self.img_expected_id = None
        self.img_expected = None
        self.img_size = None
        self.img_assembler = None
        self.img_rx_timer.stop()
        self.processed_pane.clear("Waiting for the board…")
        self.set_img_result(f"Asked the board for its image ({CMD_IMG_SEND})…")
        self.send_command(CMD_IMG_SEND)

    def send_image_to_board(self):
        if self.img_source is None:
            self.set_img_result("Open an image first (Open image…).", COLOR_WARN)
            return False
        if self.img_tx_timer.isActive():
            self.set_img_result("A transfer is still in progress.", COLOR_WARN)
            return False
        if not self.ip_edit.text().strip():
            self.set_img_result("Enter the board IP first.", COLOR_WARN)
            return False

        width, height = self.img_size_combo.currentData()
        image = self.img_source
        if (image.width(), image.height()) != (width, height):
            image = image.scaled(width, height, Qt.AspectRatioMode.IgnoreAspectRatio,
                                 Qt.TransformationMode.SmoothTransformation)
        data = qimage_to_gray_bytes(image)
        self.original_pane.set_image(image.convertToFormat(QImage.Format.Format_Grayscale8))
        self.processed_pane.clear("Waiting for the board…")

        self.img_frame_id = (self.img_frame_id % 0xFFFF) + 1
        self.img_size = (width, height)
        self.img_sent = data
        self.img_add = self.img_add_spin.value()
        self.img_expected = add_constant_saturated(data, self.img_add)
        self.img_expected_id = self.img_frame_id
        self.img_assembler = FrameAssembler(self.img_frame_id)
        self.img_tx_packets = split_into_packets(data, self.img_frame_id)
        self.img_tx_next = 0
        self.img_tx_failed = 0
        self.img_ignored = 0
        self.img_tx_times = {}
        self.img_rx_times = {}
        self.img_send_done = None
        self.img_t0 = time.perf_counter()
        self.img_rx_timer.stop()
        self.img_tx_timer.start(self.img_delay_spin.value())
        self.set_img_result(f"Frame {self.img_frame_id}: sending {len(self.img_tx_packets)} chunks "
                            f"({len(data)} bytes)…")
        self.log_line(f"frame {self.img_frame_id}: {len(data)} B in {len(self.img_tx_packets)} chunks "
                      f"to {self.ip_edit.text().strip()}:{IMG_BOARD_PORT}", COLOR_TX, tag="IMG TX →  ")
        return True

    def send_next_img_chunk(self):
        if self.img_tx_next >= len(self.img_tx_packets):
            self.img_tx_timer.stop()
            self.img_rx_timer.start(IMG_TIMEOUT_MS)
            return
        packet = self.img_tx_packets[self.img_tx_next]
        now = time.perf_counter()
        if self.img_tx_next == 0:
            self.img_t0 = now           # the clock starts when the first chunk really leaves
        self.img_tx_times[self.img_tx_next] = now
        sent = self.img_socket.writeDatagram(
            packet, QHostAddress(self.ip_edit.text().strip()), IMG_BOARD_PORT)
        if sent != len(packet):
            self.img_tx_failed += 1
        self.img_tx_next += 1
        if self.img_tx_next >= len(self.img_tx_packets):
            self.img_send_done = time.perf_counter()
            self.img_tx_timer.stop()
            self.img_rx_timer.start(IMG_TIMEOUT_MS)

    def read_img_udp(self):
        while self.img_socket.hasPendingDatagrams():
            packet = bytes(self.img_socket.receiveDatagram().data())
            t_rx = time.perf_counter()
            parsed = parse_chunk_packet(packet)
            if parsed is None:
                self.img_ignored += 1
                continue
            frame_id, index, count, payload = parsed

            asm = self.img_assembler
            if self.img_expected_id is None and (asm is None or asm.complete
                                                 or asm.frame_id != frame_id):
                # a frame the board started itself: the newest frame wins
                asm = self.img_assembler = FrameAssembler(frame_id)
                self.img_t0 = t_rx
                self.img_ignored = 0
            elif asm is None:
                self.img_ignored += 1
                continue

            status = asm.add(frame_id, index, count, payload)
            if status in ("stale", "bad"):
                self.img_ignored += 1
                continue
            if status == "dup":          # a repeated chunk changes nothing
                continue
            self.img_rx_times.setdefault(index, t_rx)
            self.img_rx_timer.start(IMG_TIMEOUT_MS)
            if asm.complete:
                self.finish_image_receive()

    def finish_image_receive(self):
        self.img_rx_timer.stop()
        asm = self.img_assembler
        data = asm.assemble()
        elapsed = max(time.perf_counter() - self.img_t0, 1e-6)
        size = self.img_size if self.img_expected is not None else guess_raw_size(len(data))
        if size is None or size[0] * size[1] != len(data):
            self.set_img_result(f"Frame {asm.frame_id} received ({len(data)} B) but its size "
                                "is unknown, cannot display it.", COLOR_WARN)
            return
        self.show_processed_gray(data, *size)

        rate = len(data) / 1024 / elapsed
        summary = (f"frame {asm.frame_id}: {asm.count} chunks, {len(data)} B, "
                   f"{elapsed * 1000:.0f} ms ({rate:.0f} KB/s)")
        if self.img_ignored:
            summary += f", {self.img_ignored} packets ignored"
        if self.img_expected is None:
            self.set_img_result("✔ " + summary, COLOR_LED_ON)
            self.log_line(summary, COLOR_BOARD, tag="IMG RX ←  ")
            return
        ok, message = compare_frames(data, self.img_expected, self.img_sent, self.img_add)
        self.set_img_result(("✔ " if ok else "✘ ") + summary + " — " + message,
                            COLOR_LED_ON if ok else COLOR_BAD)
        self.log_line(summary + " — " + message, COLOR_BOARD if ok else COLOR_BAD, tag="IMG RX ←  ")
        self.bench_record(True, ok, elapsed * 1000.0)

    def img_receive_timeout(self):
        asm = self.img_assembler
        if asm is None or asm.complete:
            return
        if not asm.chunks:
            text = (f"✘ No reply from the board within {IMG_TIMEOUT_MS} ms "
                    f"(is the image port {IMG_BOARD_PORT} handled, and is {IMG_PC_PORT} free?)")
        else:
            missing = asm.missing()
            shown = ", ".join(str(i) for i in missing[:12]) + (" …" if len(missing) > 12 else "")
            text = (f"✘ Frame {asm.frame_id} incomplete: {len(asm.chunks)} of {asm.count} chunks "
                    f"({len(missing) * 100 // asm.count}% lost). Missing: {shown}")
        if self.img_tx_failed:
            text += f"  ({self.img_tx_failed} chunks could not be sent)"
        self.set_img_result(text, COLOR_BAD)
        self.log_line(text, COLOR_BAD, tag="IMG RX ←  ")
        self.bench_record(False, False, None)

    # ------------------------------------------------------------ benchmark
    def toggle_benchmark(self):
        if self.bench_active:
            self.img_tx_timer.stop()
            self.img_rx_timer.stop()
            self.finish_benchmark(stopped=True)
            return
        if self.img_source is None:
            self.set_img_result("Open an image first (Open image…).", COLOR_WARN)
            return
        if self.img_tx_timer.isActive():
            self.set_img_result("A transfer is still in progress.", COLOR_WARN)
            return
        width, height = self.img_size_combo.currentData()
        self.bench_total = self.bench_runs_spin.value()
        self.bench_rows = []
        self.bench_rtts = []
        self.bench_info = {"width": width, "height": height, "bytes": width * height,
                           "chunks": (width * height + IMG_CHUNK - 1) // IMG_CHUNK,
                           "pause_ms": self.img_delay_spin.value(), "add": self.img_add_spin.value()}
        self.bench_active = True
        self.bench_button.setText("Stop benchmark")
        self.log_line(f"benchmark started: {self.bench_total} runs", COLOR_TX, tag="BENCH    ")
        self.start_bench_run()

    def start_bench_run(self):
        if not self.bench_active:
            return
        if not self.send_image_to_board():
            self.finish_benchmark(stopped=True)

    def bench_record(self, complete, match, frame_ms):
        """Called when a frame is complete or has timed out; stores the run and starts the next."""
        if not self.bench_active:
            return
        rtts = [(self.img_rx_times[i] - self.img_tx_times[i]) * 1000.0
                for i in sorted(self.img_rx_times) if i in self.img_tx_times]
        send_ms = None
        if self.img_send_done is not None and self.img_t0 is not None:
            send_ms = (self.img_send_done - self.img_t0) * 1000.0
        stats = latency_stats(rtts)
        self.bench_rows.append({
            "run": len(self.bench_rows) + 1, "complete": complete, "match": match,
            "frame_ms": None if frame_ms is None else round(frame_ms, 3),
            "send_ms": None if send_ms is None else round(send_ms, 3),
            "chunks_received": len(self.img_rx_times), "chunks_expected": len(self.img_tx_packets),
            "rtt_min_ms": None if stats is None else round(stats["min"], 3),
            "rtt_median_ms": None if stats is None else round(stats["median"], 3),
            "rtt_max_ms": None if stats is None else round(stats["max"], 3)})
        self.bench_rtts.extend(rtts)
        done = len(self.bench_rows)
        if done >= self.bench_total:
            self.finish_benchmark()
        else:
            self.set_img_result(f"Benchmark: run {done} of {self.bench_total}…")
            QTimer.singleShot(BENCH_GAP_MS, self.start_bench_run)

    def finish_benchmark(self, stopped=False):
        self.bench_active = False
        self.bench_button.setText("Run benchmark")
        rows = self.bench_rows
        if not rows:
            self.set_img_result("Benchmark stopped before the first run finished.", COLOR_WARN)
            return
        for line in bench_summary_text(rows, self.bench_rtts, self.bench_info).splitlines():
            self.log_line(line, COLOR_BOARD, tag="BENCH    ")
        try:
            folder = os.path.join(os.path.dirname(os.path.abspath(__file__)), BENCH_DIR_NAME)
            os.makedirs(folder, exist_ok=True)
            path = os.path.join(folder, f"bench_{datetime.now():%Y%m%d_%H%M%S}.csv")
            write_bench_csv(path, rows)
            self.log_line(f"saved {path}", COLOR_MUTED, tag="BENCH    ")
        except OSError as error:
            self.log_line(f"Cannot save the CSV file: {error}", COLOR_BAD, tag="BENCH    ")
        good = [r for r in rows if r["complete"] and r["match"]]
        frame_stats = latency_stats([r["frame_ms"] for r in rows if r["complete"] and r["frame_ms"] is not None])
        rtt_stats = latency_stats(self.bench_rtts)
        text = f"{'Benchmark stopped' if stopped else 'Benchmark done'}: {len(good)} of {len(rows)} frames OK"
        if frame_stats:
            text += f", frame median {frame_stats['median']:.1f} ms"
        if rtt_stats:
            text += f", chunk round trip median {rtt_stats['median']:.2f} ms (p95 {rtt_stats['p95']:.2f} ms)"
        self.set_img_result(("✔ " if len(good) == len(rows) else "✘ ") + text,
                            COLOR_LED_ON if len(good) == len(rows) else COLOR_BAD)

    # ----------------------------------------------------- PC -> board ping
    def start_pc_ping(self):
        if not self.ip_edit.text().strip():
            self.log_line("Enter the board IP first.")
            return
        self.pc_running = True
        self.ip_edit.setEnabled(False)
        self.start_pc_button.setEnabled(False)
        self.stop_pc_button.setEnabled(True)
        self.log_line(f"PC ping started → {self.ip_edit.text().strip()}")
        self.run_pc_ping()
        self.pc_timer.start(PING_PERIOD_MS)

    def stop_pc_ping(self):
        was_running = self.pc_running
        self.pc_running = False
        self.pc_timer.stop()
        process, self.pc_process = self.pc_process, None
        if process is not None and process.state() != QProcess.ProcessState.NotRunning:
            process.kill()
        self.ip_edit.setEnabled(True)
        self.start_pc_button.setEnabled(True)
        self.stop_pc_button.setEnabled(False)
        if was_running:
            self.log_line("PC ping stopped.")

    def run_pc_ping(self):
        # never overlap two pings (a timeout takes ~1 s)
        if self.pc_process is not None:
            return

        ip = self.ip_edit.text().strip()
        if platform.system() == "Windows":
            args = ["-n", "1", "-w", "1000", ip]
        else:
            args = ["-c", "1", "-W", "1", ip]

        process = QProcess(self)
        self.pc_process = process
        process.finished.connect(lambda *_, p=process: self.on_pc_ping_finished(p))
        process.errorOccurred.connect(lambda *_, p=process: self.on_pc_ping_error(p))
        process.start("ping", args)

    def on_pc_ping_finished(self, process):
        output = bytes(process.readAllStandardOutput().data()).decode(
            "utf-8", errors="replace"
        )
        process.deleteLater()
        if process is not self.pc_process:
            return                      # stopped meanwhile: ignore
        self.pc_process = None

        rtt = parse_ping_output(output)
        if rtt is None:
            self.pc_panel.add_timeout()
        else:
            self.pc_panel.add_reply(rtt)

    def on_pc_ping_error(self, process):
        if process is not self.pc_process:
            return
        if process.error() == QProcess.ProcessError.FailedToStart:
            self.log_line("Could not start the system 'ping' command.")
            self.stop_pc_ping()

    # ---------------------------------------------------------------- misc
    def reset_stats(self):
        self.board_panel.reset()
        self.pc_panel.reset()

    # ------------------------------------------------------------ image viewer
    def toggle_maximize_viewer(self, maximized):
        """Collapse the ping section so the viewer gets the whole window, or restore it."""
        if maximized:
            self.saved_split = self.splitter.sizes()
            total = sum(self.saved_split)
            self.splitter.setSizes([0, total])
            self.tabs.setCurrentWidget(self.viewer_tab)
            self.maximize_button.setText("⛶  Restore layout")
        else:
            if self.saved_split and sum(self.saved_split[:1]) > 0:
                self.splitter.setSizes(self.saved_split)
            else:
                total = sum(self.splitter.sizes())
                self.splitter.setSizes([total // 2, total - total // 2])
            self.maximize_button.setText("⛶  Maximize viewer")

    def apply_zoom(self):
        factor = self.zoom_combo.currentData()
        self.original_pane.set_zoom(factor)
        self.processed_pane.set_zoom(factor)

    def open_image_file(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Open image", "",
            "Images (*.png *.jpg *.jpeg *.bmp *.raw *.bin);;All files (*)")
        if not path:
            return
        try:
            image = load_gray_image(path)
        except OSError as error:
            self.log_line(f"Cannot read {path}: {error}", COLOR_BAD)
            return
        if image is None:
            self.log_line(f"Cannot open {path} (unknown format or raw size).", COLOR_BAD)
            return
        self.img_source = image
        self.original_pane.set_image(image)
        self.log_line(f"Opened {path}  ({image.width()}x{image.height()}, "
                      f"{image.width() * image.height()} bytes as grayscale)")
        self.tabs.setCurrentWidget(self.viewer_tab)

    def show_processed_gray(self, data, width, height):
        """Show an 8-bit grayscale frame that came back from the board."""
        image = gray_bytes_to_qimage(data, width, height)
        if image is None:
            self.log_line(f"Bad processed image: {len(data)} bytes for {width}x{height}.", COLOR_BAD)
            return
        self.processed_pane.set_image(image)

    def show_image(self, jpeg_bytes):
        """Show a received PNG/JPEG in the 'processed' pane."""
        image = QImage()
        if image.loadFromData(jpeg_bytes):
            self.processed_pane.set_image(image.convertToFormat(QImage.Format.Format_Grayscale8))
            self.tabs.setCurrentWidget(self.viewer_tab)

    def closeEvent(self, event):
        self.stop_pc_ping()
        self.disconnect_serial()
        self.udp_socket.close()
        self.bench_active = False
        self.img_tx_timer.stop()
        self.img_rx_timer.stop()
        self.img_socket.close()
        event.accept()


if __name__ == "__main__":

    app = QApplication(sys.argv)

    window = EthernetMonitorApp()
    window.show()

    sys.exit(app.exec())
