# UDP Image Transfer and Brightness Processing

This document describes how a grayscale image travels between the PC monitor app and the
Nucleo-F767ZI over UDP, and how the board processes it by adding a constant to every pixel
(brightness increase). The packet header format is defined in `protocol.md`; this file explains the
whole task around it.

## 1. Goal

1. The PC sends an 8-bit grayscale image to the board over Ethernet (UDP).
2. The board receives it in chunks, applies a point operation to every pixel, and sends the result back.
3. The PC checks that the returned image equals the expected one, and shows both side by side.

The point operation is a **saturating add**: `out = min(in + K, 255)`. With a positive `K` the image gets brighter.

This is the first step of the edge-vision pipeline: the transport and the processing hook are in
place, so later steps (real filters, camera input, a small CNN) only replace the processing function.

## 2. System overview

```
 PC (Python / PySide6 monitor app)                 Board (Nucleo-F767ZI, lwIP raw UDP)
 ---------------------------------                 ------------------------------------
  load image -> gray -> resize
  split into chunks + 8-byte header
  send chunk 0..N-1  ---- UDP, port 5020 ---->      udp_receive_image()    (image_transfer.c)
                                                    on_image_chunk_received() (image_protocol.c)
                                                      - validate header
                                                      - store chunk in frame buffer
                                                      - image_add_pixels()   (image_process.c)
  FrameAssembler  <---- UDP, port 5021 -----        image_proto_send_chunk() -> udp_send_image()
  compare with expected (original + K)
  show original and processed
```

| Direction | Port | Used for |
|---|---|---|
| PC -> board | 5020 | image chunks |
| board -> PC | 5021 | processed image chunks |
| PC -> board | 5006 | text commands over UDP (separate feature) |
| board -> PC | 5005 | replies to those commands |

Firmware modules:

| File | Responsibility |
|---|---|
| `image_transfer.c/.h` | UDP transport only: one pcb, receive callback, `udp_send_image(data, len)`. Knows nothing about headers. |
| `image_protocol.c/.h` | Protocol: parse and build the 8-byte header, validate chunks, store them, send chunks and frames. |
| `image_process.c/.h` | Pure pixel processing, no state: `image_add_pixels()`. |

The layers only talk through small interfaces: the transport hands the protocol a pointer and a length,
and the protocol hands the processing function a pointer, a length and an output buffer.

## 3. Why chunks

A UDP datagram that fits in one Ethernet frame (MTU 1500, so at most about 1472 bytes of UDP payload)
avoids IP fragmentation. An image is bigger, so it is cut into chunks:

- `CHUNK_SIZE = 1024` data bytes per chunk
- `HEADER_SIZE = 8` bytes in front of the data
- one packet = header + at most 1024 data bytes = at most 1032 bytes

| Image | Pixels | Bytes | Chunks |
|---|---|---|---|
| 128 x 128 | 16 384 | 16 384 | 16 |
| 320 x 240 | 76 800 | 76 800 | 75 (exact multiple of 1024) |

UDP is unreliable and does not keep order, so every chunk says where it belongs. The receiver never
assumes arrival order.

## 4. Packet format

All fields are 16-bit, **big-endian** (network byte order). Full diagram and examples are in
`protocol.md`.

| Bytes | Field | Meaning |
|---|---|---|
| 0-1 | Frame ID | Which image this chunk belongs to. Incremented per image. |
| 2-3 | Chunk Index | Position of this chunk, starting at 0. |
| 4-5 | Chunk Count | Total number of chunks in this frame. |
| 6-7 | Payload Length | Number of data bytes after the header. |

The position of a chunk inside the image is computed, not sent:

```
offset = chunk_index * CHUNK_SIZE
```

The header is written and read with shifts and masks (`(v >> 8) & 0xFF`, `(b0 << 8) | b1`), never by
copying a C struct, so the result does not depend on the compiler's struct padding or the CPU's endianness.

## 5. Board side: receiving

`on_image_chunk_received(data, len)` is called once per datagram, from the main loop through
`MX_LWIP_Process()`. A UDP datagram always arrives whole, so there is no per-byte loop.

Checks done before anything is written to memory (a failed check increments `s_rejected_rx_chunk`
and the packet is dropped):

1. `len >= HEADER_SIZE`
2. `payload_len == len - HEADER_SIZE`
3. `chunk_index < chunk_count`
4. `payload_len <= CHUNK_SIZE` and `chunk_index * CHUNK_SIZE + payload_len <= MAX_IMAGE_SIZE`

The fourth check protects the frame buffer. Without it, a malformed packet could write outside the buffer.
Compute the offset in `uint32_t` so the multiplication cannot overflow 16 bits.

Valid chunks are stored with `memcpy(image_buffer + offset, payload, payload_len)`. Storing by offset
makes a retransmitted or duplicated chunk harmless: it overwrites the same bytes with the same data.

## 6. Image processing: adding a constant

### 6.1 Operation

For every pixel `p` and a constant `K` (0 to 255):

```
out = p + K       if p + K <= 255
out = 255         otherwise
```

Saturation matters. A pixel is one byte, so 250 + 10 = 260 would wrap to 4 in `uint8_t` and a bright
area would turn dark. Clamping to 255 keeps it white.

### 6.2 Implementation

```c
void image_add_pixels(const uint8_t *data, uint16_t len, uint8_t add_val, uint8_t *dout)
{
    for (uint16_t i = 0; i < len; i++) {
        uint16_t sum = (uint16_t)data[i] + add_val;   /* 16 bits: no wrap */
        dout[i] = (sum > 255) ? 255 : (uint8_t)sum;
    }
}
```

Design points:

- The sum is computed in `uint16_t`, then clamped, then narrowed to `uint8_t`.
- The function only reads `data` and only writes `dout`. It has no static state, so it can be tested on the PC and reused for any buffer size.
- The caller owns the output buffer (`processed_chunk_buffer`, at least `CHUNK_SIZE` bytes). The function does not allocate.
- The stored frame (`image_buffer`) keeps the **original** pixels. The processed copy is only what gets sent back.

### 6.3 Processing per chunk

The board processes each chunk as it arrives and replies immediately:

```
received chunk -> validate -> store original -> image_add_pixels() -> processed_chunk_buffer
              -> image_proto_send_chunk(header, processed_chunk_buffer)
```

The reply reuses the incoming header (same frame ID, index, count and length), so the PC can reassemble
the processed image exactly like the one it sent.

## 7. Board side: sending

`image_proto_send_chunk(header, data)` builds one packet in `tx_chunk_buffer`:

1. write the 8 header bytes (big-endian),
2. `memcpy` the payload after them,
3. call `udp_send_image(tx_chunk_buffer, payload_len + HEADER_SIZE)`.

Header and data must go out in **one** UDP packet. Two separate `udp_send_image` calls would create two
datagrams, and the PC would treat the second one as a malformed chunk.

`udp_send_image` allocates a `PBUF_RAM` pbuf, copies the bytes with `pbuf_take`, sends with `udp_sendto`
to the PC on port 5021, and always calls `pbuf_free`. It returns the `err_t`. If it returns `ERR_MEM`, the
heap (`MEM_SIZE`) had no room for the pbuf and the chunk was not sent.

## 8. PC side: the monitor app

Image Viewer tab:

1. **Open image...** loads PNG, JPEG, BMP or a raw 8-bit file and converts it to grayscale.
2. The **send size** combo (128 x 128 or 320 x 240) sets the transfer size. The image is scaled to it.
3. **Expected: add** is the constant `K` the app uses to compute the expected result.
4. **Send image to board** splits the image into packets and sends one chunk per timer tick (the
   chunk pause, default 1 ms). A pause avoids filling the board's receive buffers.
5. Returned chunks go into a `FrameAssembler`, which tracks which chunk indexes arrived, ignores
   duplicates and stale frames, and reports missing chunks after a timeout.
6. When the frame is complete, the app computes `expected = saturating_add(original, K)` and compares it
   with the received bytes.

Result messages:

- match: `image matches the expected result (original + 10, capped at 255)`
- mismatch: `N of M pixels do not match the expected result (original + 10, capped at 255); first at index I: got G, expected E from original O`
- missing data: the list of missing chunk indexes after `IMG_TIMEOUT_MS` (1500 ms).

The processed image differs from the original on purpose. Only a difference from the **expected** image
is an error.

## 9. How to test

1. Flash the firmware, connect the board (default IP 192.168.1.90) and allow UDP port 5021 in the PC firewall.
2. Open a 128 x 128 image in the app and set **Expected: add** to the value built into the firmware (10 in this test).
3. Press **Send image to board**.
4. Expect a green result: `frame N: 16 chunks, 16384 B, ... ms - image matches the expected result`.
5. A larger constant (for example 50) makes the brightness change obvious to the eye.

Without a board, `fake_board.py` simulates the firmware (same ports, validation and saturating add):

```
python fake_board.py --add 10
python fake_board.py --add 10 --drop 3,7      # simulate lost chunks
```

### What the first run showed

- The echo path worked: 16 chunks, 16384 bytes, 32 ms (about 505 KB/s) with a 1 ms chunk pause.
- The first 821 pixels matched, which proved header parsing and chunk offsets were correct.
- Bright pixels were wrong: the rim of the cup turned black. Cause: the saturation test read the
  output buffer (`dout[i]`) instead of the input (`data[i]`), so it tested leftover data from a previous chunk.
- Fix: read from `data[i]`, add in 16 bits, clamp, then write once (section 6.2).

Lesson: a pass that "works" on dark pixels can hide a saturation bug. Test images should contain both
very dark and very bright areas.

## 10. Limits and next steps

- UDP has no delivery guarantee. The app detects missing chunks, but the board does not retransmit yet. A
  retry or acknowledgement scheme can be built on the frame ID and chunk index.
- The firmware currently replies per chunk. A later version keeps a complete frame in the frame buffer,
  sets a "frame complete" flag, processes the whole frame, and sends it with a paced poll function
  (one chunk per main-loop pass, retry on `ERR_MEM`).
- Size: 320 x 240 needs a frame buffer of at least 76 800 bytes. Check the linker map: the fixed lwIP heap
  address (`LWIP_RAM_HEAP_POINTER 0x20048000`) must not overlap `.bss`. The DTCM RAM is not reachable by
  the Ethernet DMA, so network buffers must stay in SRAM1.
- Sizing lwIP: `MEM_SIZE` (16384 here) feeds the TX pbufs, and `PBUF_POOL_SIZE` plus the Ethernet RX
  descriptor count limit how many chunks can arrive in a burst.
- UART commands `IMG STATUS` and `IMG SEND` are planned, so the board can report counters and push its own image.
- The processing function can be swapped for a threshold, a blur or a convolution without changing the transport.
