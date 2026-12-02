#!/usr/bin/env python3
"""Minimal MTK FM (connac2x / MT6635) control tool for FuriOS.

Talks straight to /dev/fm with the ioctls from
drivers/misc/mediatek/connectivity/fmradio/inc/fm_ioctl.h
No Android/HAL needed.
"""
import ctypes as C
import fcntl
import os
import sys
import time

DEV = "/dev/fm"

# --- ioctl helpers -----------------------------------------------------------
# _IOWR(magic=0xf5, nr, type*) -> size field is sizeof(pointer) == 8 on arm64
def _iowr(nr, size=8):
    return (3 << 30) | (size << 16) | (0xF5 << 8) | nr

IOC_POWERUP   = _iowr(0)
IOC_POWERDOWN = _iowr(1)
IOC_TUNE      = _iowr(2)
IOC_SEEK      = _iowr(3)
IOC_SETVOL    = _iowr(4)
IOC_GETVOL    = _iowr(5)
IOC_MUTE      = _iowr(6)
IOC_GETRSSI   = _iowr(7)
IOC_SCAN      = _iowr(8)
IOC_STOPSCAN  = (0 << 30) | (0xF5 << 8) | 9
IOC_GETCHIPID = _iowr(10)
IOC_RW_REG    = _iowr(12)
IOC_MONOSTEREO= _iowr(13)
IOC_GOODBCNT  = _iowr(15)
IOC_BADBCNT   = _iowr(16)
IOC_BLERRATIO = _iowr(17)
IOC_RDS_ONOFF = _iowr(18)
IOC_RDS_SUP   = _iowr(19)
IOC_ISPOWERED = _iowr(24)
IOC_GPS_RTC   = _iowr(32)
IOC_I2S_SETTING = _iowr(33)
IOC_HW_INFO   = _iowr(40)
IOC_I2S_INFO  = _iowr(41)
IOC_AUD_INFO  = _iowr(48)
IOC_SCAN_NEW  = _iowr(60)
IOC_SEEK_NEW  = _iowr(61)
IOC_TUNE_NEW  = _iowr(62)
IOC_SOFTMUTE  = _iowr(63)

BAND_UE = 1
SPACE_100K = 1
FREQ_MIN, FREQ_MAX = 8750, 10800


class TuneParm(C.LittleEndianStructure):
    _layout_ = "ms"
    _fields_ = [("err", C.c_ubyte), ("band", C.c_ubyte), ("space", C.c_ubyte),
                ("hilo", C.c_ubyte), ("deemphasis", C.c_ubyte), ("freq", C.c_ushort)]


class SeekParm(C.LittleEndianStructure):
    _layout_ = "ms"
    _fields_ = [("err", C.c_ubyte), ("band", C.c_ubyte), ("space", C.c_ubyte),
                ("hilo", C.c_ubyte), ("seekdir", C.c_ubyte), ("seekth", C.c_ubyte),
                ("freq", C.c_ushort)]


class HwInfo(C.LittleEndianStructure):
    _fields_ = [("chip_id", C.c_int), ("eco_ver", C.c_int), ("rom_ver", C.c_int),
                ("patch_ver", C.c_int), ("reserve", C.c_int)]


class I2sInfo(C.LittleEndianStructure):
    _fields_ = [("status", C.c_int), ("mode", C.c_int), ("rate", C.c_int)]


class I2sSetting(C.LittleEndianStructure):
    _fields_ = [("onoff", C.c_int), ("mode", C.c_int), ("sample", C.c_int)]


class AudInfo(C.LittleEndianStructure):
    _fields_ = [("aud_path", C.c_int), ("i2s_status", C.c_int), ("i2s_mode", C.c_int),
                ("i2s_rate", C.c_int), ("i2s_pad", C.c_int)]


class RdsGroupCntReq(C.LittleEndianStructure):
    _fields_ = [("group_type", C.c_uint16), ("reserve", C.c_uint16),
                ("cnt_req", C.c_uint16), ("cnt_res", C.c_uint16)]


def ioctl(fd, req, obj):
    n = len(bytes(obj))
    buf = bytearray(max(n, 8))          # kernel sizes the ioctl arg as a pointer
    buf[:n] = bytes(obj)
    fcntl.ioctl(fd, req, buf, True)
    ctypes_memmove(obj, buf[:n])
    return obj


def ctypes_memmove(obj, data):
    C.memmove(C.addressof(obj), bytes(data), len(data))


def errname(e):
    return {0: "OK", 1: "FAILED", 2: "EPARM", 3: "BADSTATUS", 4: "TUNE_FAILED",
            5: "SEEK_FAILED", 6: "BUSY", 7: "SCAN_FAILED"}.get(e, str(e))


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    cmd = sys.argv[1]
    fd = os.open(DEV, os.O_RDWR)
    try:
        if cmd == "status":
            v = C.c_uint32(0)
            ioctl(fd, IOC_ISPOWERED, v)
            cid = C.c_uint16(0)
            ioctl(fd, IOC_GETCHIPID, cid)
            hw = ioctl(fd, IOC_HW_INFO, HwInfo())
            vol = C.c_uint32(0)
            ioctl(fd, IOC_GETVOL, vol)
            print(f"powered_up={v.value} chipid=0x{cid.value:04x} "
                  f"hw(chip=0x{hw.chip_id:04x} eco=0x{hw.eco_ver:04x} "
                  f"rom=0x{hw.rom_ver:04x} patch=0x{hw.patch_ver:04x}) vol={vol.value}")
        elif cmd in ("powerup", "tune"):
            freq = int(sys.argv[2]) if len(sys.argv) > 2 else 8750
            p = TuneParm(band=BAND_UE, space=SPACE_100K, hilo=0, deemphasis=1, freq=freq)
            req = IOC_POWERUP if cmd == "powerup" else IOC_TUNE
            t0 = time.time()
            ioctl(fd, req, p)
            print(f"{cmd} freq={p.freq} err={p.err}({errname(p.err)}) "
                  f"({time.time()-t0:.2f}s)")
            if p.err == 0:
                r = C.c_int(0)
                ioctl(fd, IOC_GETRSSI, r)
                print(f"rssi={r.value} dBuV*10? (raw)")
        elif cmd == "rssi":
            r = C.c_int(0)
            ioctl(fd, IOC_GETRSSI, r)
            print(f"rssi={r.value}")
        elif cmd == "mono":
            m = C.c_uint16(0)
            ioctl(fd, IOC_MONOSTEREO, m)
            print(f"monostereo={m.value} (1=mono,0=stereo)")
        elif cmd == "powerdown":
            v = C.c_int(0)
            ioctl(fd, IOC_POWERDOWN, v)
            print("powerdown ok")
        elif cmd == "mute":
            v = C.c_uint32(int(sys.argv[2]) if len(sys.argv) > 2 else 1)
            fcntl.ioctl(fd, IOC_MUTE, bytearray(v))
            print(f"mute={v.value}")
        elif cmd == "vol":
            v = C.c_uint32(int(sys.argv[2]) if len(sys.argv) > 2 else 10)
            fcntl.ioctl(fd, IOC_SETVOL, bytearray(v))
            print(f"vol={v.value}")
        elif cmd == "seek":
            freq = int(sys.argv[2]) if len(sys.argv) > 2 else FREQ_MIN
            s = SeekParm(band=BAND_UE, space=SPACE_100K, seekdir=0, seekth=0, freq=freq)
            ioctl(fd, IOC_POWERUP, TuneParm(band=BAND_UE, space=SPACE_100K, hilo=0, freq=freq))
            ioctl(fd, IOC_SEEK, s)
            print(f"seek from={freq} -> freq={s.freq} err={s.err}({errname(s.err)})")
            ioctl(fd, IOC_POWERDOWN, C.c_int(0))
        elif cmd == "rds":
            sup = C.c_int(0)
            ioctl(fd, IOC_RDS_SUP, sup)
            print(f"rds_support={sup.value}")
            on = C.c_uint16(1)
            ioctl(fd, IOC_RDS_ONOFF, on)
            print("rds on")
        elif cmd == "hwinfo":
            hw = ioctl(fd, IOC_HW_INFO, HwInfo())
            print(f"chip=0x{hw.chip_id:04x} eco=0x{hw.eco_ver:04x} "
                  f"rom={hw.rom_ver} patch=0x{hw.patch_ver:x}")
        elif cmd == "aud":
            a = ioctl(fd, IOC_AUD_INFO, AudInfo())
            print(f"aud_path={a.aud_path} (0=analog,1=i2s,2=mrgif) "
                  f"i2s status={a.i2s_status} mode={a.i2s_mode} rate={a.i2s_rate} pad={a.i2s_pad}")
        elif cmd == "scan":
            lo = int(sys.argv[2]) if len(sys.argv) > 2 else FREQ_MIN
            hi = int(sys.argv[3]) if len(sys.argv) > 3 else FREQ_MAX
            step = int(sys.argv[4]) if len(sys.argv) > 4 else 10
            hits = []
            p = TuneParm(band=BAND_UE, space=SPACE_100K, hilo=0, deemphasis=1, freq=lo)
            ioctl(fd, IOC_POWERUP, p)      # chip state is per-open
            for f in range(lo, hi + 1, step):
                p.freq = f
                ioctl(fd, IOC_TUNE, p)
                if p.err:
                    continue
                r = C.c_int(0)
                ioctl(fd, IOC_GETRSSI, r)
                hits.append((r.value, f))
            hits.sort(reverse=True)
            for rssi, f in hits[:25]:
                print(f"{f/100.0:6.1f} MHz  rssi={rssi}")
            C.c_int(0)
            ioctl(fd, IOC_POWERDOWN, C.c_int(0))
        elif cmd == "i2s":
            s = I2sSetting(onoff=int(sys.argv[2]), mode=int(sys.argv[3]), sample=int(sys.argv[4]))
            ioctl(fd, IOC_I2S_SETTING, s)
            print(f"i2s onoff={s.onoff} mode={s.mode} sample={s.sample}")
        elif cmd == "hold":
            freq = int(sys.argv[2]) if len(sys.argv) > 2 else 8750
            secs = int(sys.argv[3]) if len(sys.argv) > 3 else 30
            p = TuneParm(band=BAND_UE, space=SPACE_100K, hilo=0, deemphasis=1, freq=freq)
            ioctl(fd, IOC_POWERUP, p)
            ioctl(fd, IOC_GETRSSI, C.c_int(0))
            try:
                ioctl(fd, IOC_I2S_SETTING, I2sSetting(1, 0, 2))
            except OSError as e:
                print(f"i2s setting not available: {e}", flush=True)
            ioctl(fd, IOC_SETVOL, C.c_uint32(15))
            ioctl(fd, IOC_MUTE, C.c_uint32(0))
            print(f"tuned {p.freq/100.0} err={p.err} holding {secs}s", flush=True)
            time.sleep(secs)
            ioctl(fd, IOC_POWERDOWN, C.c_int(0))
        elif cmd == "read":
            n = int(sys.argv[2]) if len(sys.argv) > 2 else 1
            for i in range(n):
                d = os.read(fd, 512)
                print(i, d.hex())
                time.sleep(0.5)
        else:
            print("unknown cmd", cmd)
            return 2
    finally:
        os.close(fd)
    return 0


if __name__ == "__main__":
    sys.exit(main())
