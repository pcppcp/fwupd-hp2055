#!/usr/bin/env python3
"""HP LaserJet P2055 ("PARIS") network firmware updater.

Re-implements the network path of HP's FWUpdate.exe (CFWDownloadNtwk::GetFWVersion / BurnFlash),
reverse-engineered from the 20141201 package. Raw TCP to port 9100, PJL -> ACL language.

  python3 hpfw.py version 192.168.2.172
  python3 hpfw.py flash   192.168.2.172 extracted/hp2055dn.bin
"""
import argparse, re, socket, struct, sys, time

PORT = 9100
UEL = b"\x1b%-12345X"
ENTER_ACL = b"@PJL ENTER LANGUAGE=ACL\r\n"
ACL_PREFIX, CMD_GET_VERSION, CMD_BURN_FLASH, STATUS_SUCCESS = 0xAC, 0x01, 0x0F, 0x01
CODE_ONLY_MAGIC = b"\xaa\x55\x41\x54"   # FWUpdate: "BIN File, Code Only" -> burn flags 3
FULL_PART_MAGIC_OFS = 0x10000           # magic here instead -> "Full Part" -> flags 4
PARIS_BURN_WAIT = 80                    # FWUpdate sleeps 80 s (0x13880 ms) for PARIS before reading reply
REPLY_TIMEOUT = 60                      # SO_RCVTIMEO 0xEA60 ms


def checksum(data: bytes) -> int:
    """Port of FWUpdate 0x401190: one's-complement sum of BE words, with its int32 wraparound quirks."""
    n = len(data) // 2
    s = sum(struct.unpack(f">{n}H", data[: 2 * n])) & 0xFFFFFFFF
    if len(data) & 1:
        s = (s + data[-1]) & 0xFFFFFFFF          # odd trailing byte added unshifted, like the original
    def sar16(v):                                # arithmetic >>16 on int32
        v = v - (1 << 32) if v & 0x80000000 else v
        return v >> 16
    c = sar16(s)
    while c:
        s = ((s & 0xFFFF) + c) & 0xFFFFFFFF
        c = sar16(s)
    return ~s & 0xFFFF


def connect(host, timeout=20):
    s = socket.create_connection((host, PORT), timeout=timeout)
    return s


def recv_exact(s, n):
    buf = b""
    while len(buf) < n:
        chunk = s.recv(n - len(buf))
        if not chunk:
            raise IOError(f"connection closed after {len(buf)}/{n} bytes")
        buf += chunk
    return buf


def check_reply(r, cmd):
    pre, c, st = struct.unpack(">HHH", r[:6])
    if pre != ACL_PREFIX: raise IOError(f"bad ACL prefix {pre:#x} in reply {r.hex()}")
    if c != cmd: raise IOError(f"reply for cmd {c:#x}, expected {cmd:#x}: {r.hex()}")
    if st != STATUS_SUCCESS: raise IOError(f"printer returned status {st:#x}: {r.hex()}")


def pjl_id(host):
    with connect(host, 10) as s:
        s.sendall(UEL + b"@PJL INFO ID\r\n" + UEL)
        data = b""
        try:
            while b"\x0c" not in data and len(data) < 4096:
                c = s.recv(1024)
                if not c: break
                data += c
        except socket.timeout:
            pass
    lines = data.decode(errors="replace").replace("\x0c", "").splitlines()
    return lines[1].strip().strip('"') if len(lines) > 1 else data.decode(errors="replace").strip()


def get_version(host) -> str:
    with connect(host) as s:
        s.sendall(UEL + ENTER_ACL + struct.pack(">HH12x", ACL_PREFIX, CMD_GET_VERSION))
        r = recv_exact(s, 16)
        s.sendall(UEL)
    check_reply(r, CMD_GET_VERSION)
    return r[6:14].split(b"\0")[0].decode(errors="replace")


def bin_info(data: bytes):
    if data[:4] == CODE_ONLY_MAGIC:
        flags = 3
    elif data[FULL_PART_MAGIC_OFS:FULL_PART_MAGIC_OFS + 4] == CODE_ONLY_MAGIC:
        flags = 4
    else:
        raise ValueError("not an HP P2055 .bin (magic AA554154 not found); NAND/PKG files are not supported")
    m = re.search(rb"HP LaserJet [^\x00\"]+\x00*\"?\s*(\d{8})", data[-4096:]) or \
        re.search(rb"HP LaserJet P20\d\d[^\d]{0,8}(\d{8})", data)
    return flags, (m.group(1).decode() if m else None)


def flash(host, data, flags):
    hdr = struct.pack(">HHHHII", ACL_PREFIX, CMD_BURN_FLASH, flags, checksum(data), 0, len(data))
    with connect(host, 120) as s:
        s.sendall(UEL + ENTER_ACL + hdr)
        print(f"sending {len(data)} bytes ...", flush=True)
        s.sendall(data)
        print(f"sent; waiting {PARIS_BURN_WAIT}s for the printer to burn flash (DO NOT power off) ...", flush=True)
        time.sleep(PARIS_BURN_WAIT)
        s.settimeout(REPLY_TIMEOUT)
        r = recv_exact(s, 16)
    check_reply(r, CMD_BURN_FLASH)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("version", help="read model and firmware datecode (read-only)")
    v.add_argument("host")
    f = sub.add_parser("flash", help="burn a firmware .bin")
    f.add_argument("host"); f.add_argument("bin")
    f.add_argument("--force", action="store_true", help="flash even if not newer / model check fails")
    f.add_argument("--yes", action="store_true", help="don't ask for confirmation")
    a = ap.parse_args()

    model = pjl_id(a.host)
    cur = get_version(a.host)
    print(f"printer: {model}\ncurrent datecode: {cur}")
    if a.cmd == "version":
        return

    data = open(a.bin, "rb").read()
    flags, newv = bin_info(data)
    print(f"file: {a.bin} ({len(data)} bytes, datecode {newv}, flags {flags}, checksum {checksum(data):#06x})")
    problems = []
    if "P2055" not in model: problems.append(f"printer model '{model}' is not a P2055")
    if newv and cur.isdigit() and int(newv) <= int(cur): problems.append("file is not newer than the printer firmware")
    for p in problems: print("WARNING:", p)
    if problems and not a.force:
        sys.exit("refusing; use --force to override")
    if not a.yes and input("Flash now? Power loss during update can brick the printer. Type YES: ") != "YES":
        sys.exit("aborted")
    flash(a.host, data, flags)
    print("burn reported success; printer will restart. Waiting for it to come back ...")
    for _ in range(40):
        time.sleep(15)
        try:
            print("new datecode:", get_version(a.host)); return
        except OSError:
            pass
    print("printer not answering yet; check its config page in a few minutes")


if __name__ == "__main__":
    main()
