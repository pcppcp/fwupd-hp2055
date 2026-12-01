# hpfw.py — HP LaserJet P2055 network firmware updater

A small Python 3 tool (standard library only) for updating the firmware of an
HP LaserJet P2055 series printer over the network, without Windows or HP's
`FWUpdate.exe`. It re-implements the network path of HP's updater, which was
reverse-engineered from the `ljp2050_Series_FW_Update_20141201_signed.exe`
package.

Tested with a P2055dn, flashing datecode 20100308 → 20141201.

## 1. Extract the firmware from HP's installer

The `.exe` is a 7-Zip self-extracting archive, so `7z` can unpack it directly:

```bash
7z x ljp2050_Series_FW_Update_20141201_signed.exe -oextracted
```

Contents:

| File             | Purpose                                          | Datecode |
|------------------|--------------------------------------------------|----------|
| `hp2055dn.bin`   | P2055dn, P2055x (models with a network card)     | 20141201 |
| `hp2055d.bin`    | P2055d, P2055s, plain P2055                      | 20120615 |
| `Properties.ini` | Maps each model to its `.bin`                    |          |
| `FWUpdate.exe`   | HP's Windows updater (not needed)                |          |

Each `.bin` ends with an "HP Signed File Fingerprint" block that contains the
datecode. Use `strings extracted/hp2055dn.bin | tail` to see it.

## 2. Usage

Read the model and current firmware datecode. This is read-only and safe:

```bash
python3 hpfw.py version 192.168.2.172
```

Flash a firmware file:

```bash
python3 hpfw.py flash 192.168.2.172 extracted/hp2055dn.bin
```

Before sending anything, the tool:
- checks that the printer reports itself as a P2055,
- checks that the file's datecode is newer than the printer's,
- asks you to type `YES`.

It then sends the file, waits 80 s while the printer burns it, checks the
printer's reply, and polls until the printer comes back with its new datecode.

Options:
- `--force` flashes even if the model or version checks fail.
- `--yes` skips the confirmation prompt.

**Choosing the right file is up to you.** The printer only reports "P2055
Series", so the tool cannot tell the d and dn models apart. A printer with a
network port needs `hp2055dn.bin`.

## 3. Safety

- The `.bin` files are code-only. The printer's boot sector is never rewritten.
- The printer receives the whole file and verifies its checksum, signature,
  platform ID and idle state *before* erasing anything. A broken network
  transfer is rejected without changing anything.
- The risky window is the erase and burn, about 80 s after the upload.
  **Do not power off the printer** until it is back and reports the new
  datecode. A UPS is recommended.
- No documented recovery mode exists. If the printer is bricked, the fix is
  a replacement formatter board.

## 4. Protocol

All traffic is raw TCP to port 9100, and all integers are big-endian.

```
ESC%-12345X                     PJL UEL
@PJL ENTER LANGUAGE=ACL\r\n     switch to HP's ACL command mode
<16-byte ACL command> [payload]
<- 16-byte ACL reply
```

ACL command, 16 bytes:

| Offset | Size | Field                                                    |
|--------|------|----------------------------------------------------------|
| 0      | 2    | prefix `0x00AC`                                           |
| 2      | 2    | command: `0x0001` GET_VERSION, `0x000F` BURN_FLASH        |
| 4      | 2    | burn flags: 3 = code-only file, 4 = full-part file        |
| 6      | 2    | checksum of the payload                                   |
| 8      | 4    | 0                                                         |
| 12     | 4    | payload length                                            |

The payload is the `.bin` file, sent unchanged.

ACL reply, 16 bytes:

| Offset | Size | Field                                                    |
|--------|------|----------------------------------------------------------|
| 0      | 2    | `0x00AC`                                                  |
| 2      | 2    | echoed command                                            |
| 4      | 2    | status (`0x0001` = success)                               |
| 6      | 8    | GET_VERSION only: datecode, ASCII, NUL-padded             |

- **Checksum:** the ones'-complement sum of the payload's 16-bit big-endian
  words, with the carry folded back in. An odd trailing byte is added
  unshifted. This matches FWUpdate.exe at `0x401190`.
- **File type** (from FWUpdate.exe at `0x401620`):
  - magic `AA554154` at offset 0 means a code-only file (flags 3);
  - the same magic at offset `0x10000` means a full-part file (flags 4);
  - `NAND` packages use a different flow that this tool doesn't implement.
- **Timing:** for this printer family (internal name "PARIS"), HP's updater
  waits 80 s after the upload before reading the reply, then allows 60 s for
  the reply to arrive.

## 5. Not supported

- USB or parallel connections.
- NAND package (`DNAN`) firmware files.
- Other printer models (untested).
