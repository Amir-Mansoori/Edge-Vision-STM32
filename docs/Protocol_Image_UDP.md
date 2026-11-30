# Image transfer protocol (UDP)

## Chunk header

Every UDP packet that carries image data starts with an 8-byte header, followed by the
image bytes of that chunk. All fields are unsigned 16-bit integers in **big-endian**
(network byte order): the most significant byte is sent first.

```
Byte        0         1         2         3         4         5         6         7    
       +---------+---------+---------+---------+---------+---------+---------+---------+
       |      Frame ID     |    Chunk Index    |    Chunk Count    |   Payload Length  |
       +-------------------+-------------------+-------------------+-------------------+
```

| Offset | Size | Field          | Meaning                                                              |
|-------:|-----:|----------------|----------------------------------------------------------------------|
| 0      | 2    | Frame ID       | Which image this chunk belongs to. Increases by 1 for each new image. |
| 2      | 2    | Chunk Index    | Position of this chunk in the image, starting at 0.                  |
| 4      | 2    | Chunk Count    | Total number of chunks in the image.                                 |
| 6      | 2    | Payload Length | Number of image bytes that follow the header in this packet.         |

## Where the header sits in the packet

```
+----------+----------+----------+----------------------+----------------------+
| Ethernet |    IP    |   UDP    |   Chunk header       |  Image data          |
|  header  |  header  |  header  |   (8 bytes)          |  (1..1024 bytes)     |
+----------+----------+----------+----------------------+----------------------+
|<-- built by lwIP / the MAC --> |   <-- UDP payload (built by our code) -->   |
```

lwIP and the Ethernet MAC build the Ethernet, IP and UDP headers. The chunk header is just
the first 8 bytes of the UDP payload, so lwIP treats it as ordinary data.

## Placing a chunk in the frame buffer

```
offset = Chunk Index * CHUNK_SIZE          (CHUNK_SIZE = 1024)
frame_buffer[offset .. offset + Payload Length - 1] = image bytes of this packet
```

## Example: 128x128 grayscale image (16384 bytes), frame 5

| Packet | Frame ID | Chunk Index | Chunk Count | Payload Length | Header bytes (hex)        | Image bytes     |
|-------:|---------:|------------:|------------:|---------------:|---------------------------|-----------------|
| 1      | 5        | 0           | 16          | 1024           | `00 05 00 00 00 10 04 00` | 0 .. 1023       |
| 2      | 5        | 1           | 16          | 1024           | `00 05 00 01 00 10 04 00` | 1024 .. 2047    |
| ...    |          |             |             |                |                           |                 |
| 16     | 5        | 15          | 16          | 1024           | `00 05 00 0F 00 10 04 00` | 15360 .. 16383  |

A 320x240 image (76800 bytes) is 75 chunks of 1024 bytes.

## Checks before using a received packet

1. UDP payload length is at least 8.
2. `Payload Length == UDP payload length - 8`.
3. `Chunk Index < Chunk Count`.
4. `Chunk Index * CHUNK_SIZE + Payload Length` fits in the frame buffer.

A packet that fails any check is dropped.

## Memory Settings in STM32CubeMX
MEM_SIZE = 16384 bytes (16 KB)
## UDP Port settings for image transfer
Firmware UDP port listening for images: UDP_IMG_PORT 5020

PC port listening for images: UDP_DST_IMG_PORT 5021
