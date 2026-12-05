# Baseline measurements

## Build size

Output of `arm-none-eabi-size Hello_World.elf` (STM32F767ZI, 2 MB flash, 512 KB RAM):

| text | data | bss | dec | hex |
| ---: | ---: | ---: | ---: | ---: | 
| 92284 | 496 | 55416 | 148196 | 242e4 |

Derived values:

| Memory | Sections | Bytes | KB | Share of device |
| --- | --- | ---: | ---: | ---: |
| Flash | `text` + `data` | 92780 | 90.6 | 4.4 % of 2 MB |
| Static RAM | `data` + `bss` | 55912 | 54.6 | 10.7 % of 512 KB |

Notes:

- `text` holds code and constants, `data` holds initialised variables (stored in flash and copied to RAM at start-up), and `bss` holds zero-initialised variables.
- The reserved minimum heap and stack are part of `bss`.


## UDP image round trip

_To be filled in from the monitor app benchmark (summary lines and CSV)._
