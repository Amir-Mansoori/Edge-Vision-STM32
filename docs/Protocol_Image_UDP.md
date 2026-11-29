four header fields

Frame id: which image this packet belongs to. It increases by one for every image. If a late packet from frame 5 arrives while you are collecting frame 6, the id tells you to ignore it. It also lets the PC match the returned image to the one it sent.
Chunk index: the position of this packet inside the image (0, 1, 2, ...). It tells the receiver where to put the data: offset = chunk_index × 1024 in the frame buffer. Packets can arrive out of order or be lost, and the index still places each one correctly.
Chunk count: how many packets make up the whole image (16 for 128×128). It tells the receiver when the frame is complete, and lets it reject nonsense (an index at or above the count).
Payload length: how many image bytes are in this packet. Most are 1024, but the last chunk can be shorter (with a chunk size of 1400, the last chunk of 16384 bytes carries 984). It is also a consistency check: it must equal the UDP data length minus the 8 header bytes, otherwise the packet is damaged or truncated.
