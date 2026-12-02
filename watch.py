"""1단계: 관찰 전용 감시 (게임/에뮬레이터 상태를 기록만 하고, 절대 화면을 조작하지 않음)

하는 일
  1. 10초마다 게임 프로세스 생사 확인 (pidof) → 살아있다 → 죽었다 로 바뀐 순간만 로그·관리자 알림
  2. 죽은 순간 logcat(events/crash 포함)과 메모리 상태를 logs/blackbox/death_*.txt 로 저장
  3. 60초마다 메모리 수치를 logs/blackbox/stats_날짜.csv 에 한 줄 기록
  4. 시작 30초 뒤 스크린샷 속도(PNG vs raw)를 한 번 측정해 로그에 남김
실패해도 봇 본체에는 영향 없음 (모든 예외를 삼킴, 데몬 스레드)
"""
import asyncio
import re
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

POLL_SEC = 10
STATS_SEC = 60
KEEP_DAYS = 14


def _sh(d, cmd: str, timeout: int = 8) -> str:
    return d.shell(cmd, timeout=timeout) or ""


def _pid(d, package: str) -> int | None:
    out = _sh(d, f"pidof {package}").strip().split()
    return int(out[0]) if out and out[0].isdigit() else None


def _meminfo(d) -> tuple[int, int]:
    """(MemAvailable KB, MemFree KB)"""
    txt = _sh(d, "cat /proc/meminfo")
    av = re.search(r"MemAvailable:\s+(\d+)", txt)
    fr = re.search(r"MemFree:\s+(\d+)", txt)
    return (int(av.group(1)) if av else -1, int(fr.group(1)) if fr else -1)


def _rss_kb(d, pid: int) -> int:
    m = re.search(r"VmRSS:\s+(\d+)", _sh(d, f"cat /proc/{pid}/status"))
    return int(m.group(1)) if m else -1


def _cleanup(dirpath: Path):
    limit = time.time() - KEEP_DAYS * 86400
    for p in dirpath.glob("*"):
        try:
            if p.is_file() and p.stat().st_mtime < limit:
                p.unlink()
        except OSError:
            pass


def _benchmark(d, log):
    """스크린샷 속도 측정: 기존 방식(PNG) vs raw. 결과는 로그 한 줄"""
    res = {}
    try:
        t = []
        for _ in range(5):
            s = time.perf_counter()
            d.screenshot()
            t.append(time.perf_counter() - s)
        res["PNG(현재방식)"] = t
    except Exception as e:
        res["PNG(현재방식)"] = repr(e)
    try:
        t = []
        n = 0
        for _ in range(5):
            s = time.perf_counter()
            data = d.shell("screencap", encoding=None, timeout=15)
            t.append(time.perf_counter() - s)
            n = len(data)
        res[f"raw({n // 1024}KB)"] = t
    except Exception as e:
        res["raw"] = repr(e)
    parts = []
    for k, v in res.items():
        if isinstance(v, list):
            v = sorted(v)
            parts.append(f"{k} 중앙값 {v[len(v) // 2] * 1000:.0f}ms (최소 {v[0] * 1000:.0f}/최대 {v[-1] * 1000:.0f})")
        else:
            parts.append(f"{k} 실패 {v[:80]}")
    log("감시 속도측정", " | ".join(parts))


def start(get_device, package: str, base: Path, log, notify=None, loop=None, in_maintenance=None):
    """get_device(): 재연결 없이 AdbDevice만 돌려주는 함수. log(event, detail). notify(text) 코루틴 함수(선택)"""
    outdir = Path(base) / "logs" / "blackbox"

    def alert(text: str):
        if notify is None or loop is None:
            return
        try:
            asyncio.run_coroutine_threadsafe(notify(text), loop)
        except Exception:
            pass

    def dump_death(d, since: float):
        try:
            outdir.mkdir(parents=True, exist_ok=True)
            fn = outdir / f"death_{datetime.now():%Y%m%d_%H%M%S}.txt"
            parts = [f"게임 사망 감지 {datetime.now():%Y-%m-%d %H:%M:%S} (생존 {int(time.time() - since)}초)\n"]
            for title, cmd in [
                ("meminfo", "cat /proc/meminfo"),
                ("logcat(전 버퍼 최근 600줄: events=am_kill/am_proc_died 포함)", "logcat -b all -d -t 600"),
                ("foreground", "dumpsys window | grep -E 'mCurrentFocus|mFocusedApp'"),
            ]:
                try:
                    parts.append(f"\n===== {title} =====\n" + _sh(d, cmd, timeout=20))
                except Exception as e:
                    parts.append(f"\n===== {title} 실패: {e!r}")
            fn.write_text("".join(parts), "utf-8")
            return fn.name
        except Exception as e:
            return f"저장 실패 {e!r}"

    def run():
        time.sleep(30)
        try:
            _benchmark(get_device(), log)
        except Exception as e:
            log("감시 속도측정", f"실패 {e!r}")
        alive_pid = None
        alive_since = 0.0
        last_stats = 0.0
        last_clean = 0.0
        while True:
            try:
                d = get_device()
                pid = _pid(d, package)
                now = time.time()
                if pid and pid != alive_pid:
                    if alive_pid is None:
                        log("감시", f"게임 실행 중 확인 (pid {pid})")
                    else:
                        log("감시", f"게임 pid 변경 {alive_pid}→{pid} (재시작됨)")
                    alive_pid, alive_since = pid, now
                elif not pid and alive_pid:
                    name = dump_death(d, alive_since)
                    up = int(now - alive_since)
                    log("게임 사망 감지", f"pid {alive_pid} 생존 {up}초, 기록: logs/blackbox/{name}")
                    maint = in_maintenance() if in_maintenance else False
                    if not maint:
                        alert(f"⚠️ 게임이 꺼졌어요 (생존 {up // 60}분). 아직은 감시만 하고 자동 재실행은 하지 않아요. "
                              f"원인 기록: logs/blackbox/{name}")
                    alive_pid = None
                if now - last_stats >= STATS_SEC:
                    last_stats = now
                    av, fr = _meminfo(d)
                    rss = _rss_kb(d, pid) if pid else -1
                    outdir.mkdir(parents=True, exist_ok=True)
                    f = outdir / f"stats_{datetime.now():%y%m%d}.csv"
                    new = not f.exists()
                    with f.open("a", encoding="utf-8") as fh:
                        if new:
                            fh.write("time,game_pid,game_rss_kb,mem_available_kb,mem_free_kb\n")
                        fh.write(f"{datetime.now():%H:%M:%S},{pid or 0},{rss},{av},{fr}\n")
                if now - last_clean >= 3600:
                    last_clean = now
                    if outdir.exists():
                        _cleanup(outdir)
            except Exception:
                # ADB가 끊겼거나 에뮬레이터 부팅/재부팅 중이면 조용히 건너뜀 (사망으로 오인하지 않음)
                pass
            time.sleep(POLL_SEC)

    threading.Thread(target=run, name="watch", daemon=True).start()
