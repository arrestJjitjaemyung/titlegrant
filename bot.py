"""
LDPlayer 칭호 임명 디스코드 봇
필요: pip install -U discord.py adbutils pillow   (discord.py 2.6 이상 권장: 닉네임·동맹을 한 창에서 입력)
환경변수: GAME_PACKAGE(게임 패키지명, 기본 com.aniplex.resu), DISCORD_TOKEN, ADMIN_ID(내 디코 유저ID), ADB_SERIAL(기본 127.0.0.1:5555)
         GUILD_ID(우리 길드 서버ID, 권장), MEMBER_ROLE_ID(길드원 역할ID, 선택)
※ 길드 설치 전용: 서버 안에서만 동작하고 DM·유저 설치로는 쓸 수 없음
※ 에뮬레이터에 ADBKeyboard 설치 필요 (봇이 연결할 때 자동으로 기본 키보드로 지정함)
         CLEAN_CHANNEL_IDS(관리자·봇 외 메시지를 자동 삭제할 채널ID, 쉼표 구분, 선택)
※ users.json / titles.json 은 봇이 켜진 상태에서 직접 고쳐도 바로 반영됨
※ 로그: logs/log_YYMMDD.txt (한국 시간 기준 하루 한 파일)
※ 언어: lang.json(KOR/ENG 문구, bot.py와 같은 폴더에 있어야 함) / langs.json(유저별 /languages 설정)
※ 웹페이지(2.0.0): WEB_INVITE=1 을 넣으면 web.html로 칭호 신청 웹페이지가 켜짐 (디스코드 없이 닉네임+PIN)
         가입은 관리자가 디스코드 /초대 로 만든 초대 코드로만 (닉네임·동맹은 코드에 정해져 있고 이용자가 고르지 않음)
         (대안) 동맹별 코드 WEB_CODE_KULC / WEB_CODE_BKOR / WEB_CODE_ONIC: 입력한 코드로 동맹이 정해짐
         WEB_PORT(기본 8080), WEB_HOST(기본 127.0.0.1: 이 PC에서만 접속, 외부 공개는 Cloudflare Tunnel 등으로)
         WEB_TERMS_URL / WEB_PRIVACY_URL(이용약관·개인정보 처리방침 주소, 기본 /terms /privacy) / web_secret.key(로그인 서명 키, 자동 생성)
"""
import asyncio
import base64
import hashlib
import hmac
import io
import json
import math
import os
import re
import secrets
import time
from datetime import datetime, time as dtime, timedelta, timezone
from html import escape as html_escape
from pathlib import Path

import adbutils
import discord
import watch  # 1단계 관찰 전용 감시 (watch.py)
try:  # 2단계 화면 인식 (opencv-python-headless 필요). 없으면 기존 방식(고정 대기)으로 동작
    import screen
except Exception as _e:  # noqa
    screen = None
    print(f"[info] 화면 인식을 끄고 시작합니다 (pip install opencv-python-headless numpy 필요): {_e!r}")
from aiohttp import web
from discord import app_commands

TOKEN = os.environ["DISCORD_TOKEN"]
ADMIN_ID = int(os.environ["ADMIN_ID"])
SERIAL = os.environ.get("ADB_SERIAL", "127.0.0.1:5555")
GUILD_ID = int(os.environ.get("GUILD_ID") or 0)              # 0이면 서버 제한 없음
MEMBER_ROLE_ID = int(os.environ.get("MEMBER_ROLE_ID") or 0)  # 0이면 역할 제한 없음

BASE = Path(__file__).parent
USERS_FILE = BASE / "users.json"    # 유저ID → {"nickname": 인게임 닉네임, "discord": 디스코드 이름}
TITLES_FILE = BASE / "titles.json"  # 칭호 번호 → 현재 보유자
LOG_DIR = BASE / "logs"
COOLDOWN = 5 * 60  # 칭호 동결 시간(초) 기본값
COOLDOWN_BY_TITLE = {4: 20 * 60, 5: 20 * 60}  # 특공대장·돌격대장은 최소 20분 홀드 (보유자도 그동안 다른 칭호로 못 바꿈)
ALLIANCES = ["KULC", "bkor", "ONIC"]  # 칭호를 신청할 수 있는 동맹 (등록 때 고르는 목록, 디스코드·웹 공통)
# 이 목록에 없는 동맹(예전 '기타' 등)으로 저장된 분은 칭호 신청이 막히고, /개인정보에서 동맹을 다시 골라야 함
CLEAN_CHANNEL_IDS = {int(c) for c in os.environ.get("CLEAN_CHANNEL_IDS", "").replace(" ", "").split(",") if c}  # 관리자·봇 외 메시지 자동 삭제 채널
ADB_IME = "com.android.adbkeyboard/.AdbIME"
# 원래 키보드로 되돌리기: adb shell ime set com.android.inputmethod.pinyin/.InputService

KST = timezone(timedelta(hours=9))  # 한국은 서머타임이 없어 고정 +9 (윈도우에서 tzdata 설치 불필요)

# ======================== 설정 (여기만 고치면 됨) ========================
TITLE_NAMES = {1: "최고 전략가", 2: "신병대장", 3: "의무대장", 4: "특공대장", 5: "돌격대장"}
MINISTER_NO = 6  # 내무장관: 관리자가 /내무장관 명령으로만 임명·해제 (길드원 패널에는 없음)
NAME_ALL = {**TITLE_NAMES, MINISTER_NO: "내무장관"}

# LDPlayer 키매핑(.kmp)에서 가져온 좌표. 화면 대비 비율 (10000 = 100%)
KEYS = {
    "1": (4406, 3313), "2": (7344, 7150), "3": (4441, 5138),
    "4": (4392, 7113), "5": (7351, 5188),
    "R": (3978, 7925),  # 해제
    "A": (5966, 7925),  # 임명
    "T": (5018, 2300),  # 닉네임 입력칸
    "E": (7365, 2275),  # 검색(엔터)
    "F": (3338, 3813),  # 유저 선택
    "C": (5917, 6600),  # 컨펌
    "6": (7372, 3300),  # 내무장관 (KMP key 54)
    "BS": (387, 600),   # 백스페이스 (좌상단 뒤로가기)
}

# 칭호 임명 순서: (단계, 다음 단계까지 대기 초)
# "TITLE" = 사용자가 고른 칭호 키(1~5), "TYPE" = 입력칸 비우고 닉네임 입력, 나머지는 KEYS의 키
APPOINT_STEPS = [
    ("TITLE", 1.0),
    ("A", 1.0),
    ("T", 0.7),
    ("TYPE", 0.5),
    ("E", 1.5),
    ("F", 1.0),
    ("C", 1.0),
    ("BS", 1.0),  # 마지막에 백스페이스로 창 닫기
]

# 이미 다른 칭호를 가진 사람(또는 자리를 차지한 사람)은 임명 전에 먼저 해제: [칭호 키] - R - 백스페이스
DISMISS_AFTER_KEY = [("R", 1.0), ("BS", 1.0)]

# 게임 실행: 런처 아이콘 좌표 대신 패키지명으로 직접 실행 (런처가 바뀌어도 상관없음)
GAME_PACKAGE = os.environ.get("GAME_PACKAGE") or "com.aniplex.resu"

# 초기세팅: 게임 홈화면 이후 세팅 매크로 (KMP 파일의 9번 키 매크로 원본 그대로, 세로 540x960 기준)
SETUP_MACRO = (
    "size 540 960\rtouch 24 866\rwait 5000\rtouch 200 44\rwait 1000\rtouch 75 435\rwait 1000\r"
    "touch 423 270\rwait 5000\rtouch 270 480\rwait 1000\rtouch 234 435\rwait 1000\r"
    "touch 376 841\rwait 1000\rtouch 34 490"
)

# 화면 인식 가드: 요청이 오면 Idle 화면인지 확인하고 아니면 복구, 단계마다 화면 확인. SCREEN_GUARD=0 이면 기존 방식
SCREEN_GUARD = os.environ.get("SCREEN_GUARD", "1").strip().lower() not in ("0", "false", "off", "no") and screen is not None

# 점검 시간 (한국 시간): 매일 0시 재부팅에 맞춰 이 사이에는 모든 요청을 막음 (관리자는 예외)
MAINT_START = dtime(23, 55)
MAINT_END = dtime(0, 5)

# 자동 시작: 봇이 켜지면 LAUNCH_DELAY초 뒤 게임 실행 → SETUP_DELAY초 뒤 초기 세팅 (그동안 칭호 요청은 거부)
AUTO_SETUP = os.environ.get("AUTO_SETUP", "1").strip().lower() not in ("0", "false", "off", "no")  # 에뮬·게임이 이미 켜져 있을 때 봇만 재시작하면 AUTO_SETUP=0
LAUNCH_DELAY = int(os.environ.get("LAUNCH_DELAY") or 50)
SETUP_DELAY = int(os.environ.get("SETUP_DELAY") or 150)

# 웹페이지: 동맹별 코드(WEB_CODE_동맹이름, 예: WEB_CODE_KULC)가 하나라도 있으면 켜짐. 처음 등록할 때만 물어보고, 코드로 동맹이 정해짐
# 코드를 바꾸거나 지워도 이미 등록한 분에게는 영향 없음 (코드를 지운 동맹은 신규 웹 가입만 막힘)
ALLIANCE_CODES = {a: os.environ.get(f"WEB_CODE_{a.upper()}", "").strip() for a in ALLIANCES}
ALLIANCE_CODES = {a: c for a, c in ALLIANCE_CODES.items() if c}
if len({c.casefold() for c in ALLIANCE_CODES.values()}) < len(ALLIANCE_CODES):
    raise SystemExit("동맹별 웹 코드(WEB_CODE_...)가 서로 같아요. 동맹마다 다른 코드를 써 주세요.")
INVITE_ONLY = os.environ.get("WEB_INVITE", "").strip().lower() in ("1", "true", "on", "yes")  # 웹 가입은 관리자가 /초대 로 만든 코드로만
WEB_ON = bool(ALLIANCE_CODES or INVITE_ONLY)  # 웹 가입은 초대 코드(WEB_INVITE) 또는 동맹별 코드로만: 어느 쪽이든 동맹은 코드가 정하고 이용자가 고르지 않음
WEB_HOST = os.environ.get("WEB_HOST") or "127.0.0.1"
WEB_PORT = int(os.environ.get("WEB_PORT") or 8080)
WEB_TERMS_URL = os.environ.get("WEB_TERMS_URL", "").strip() or "/terms"  # 기본은 이 봇 웹페이지의 /terms, /privacy (legal 폴더의 문서)
WEB_PRIVACY_URL = os.environ.get("WEB_PRIVACY_URL", "").strip() or "/privacy"
WEB_SESSION_DAYS = 14  # 웹 로그인 유지 기간 (로그인한 날부터 14일, 이미 로그인된 쿠키는 당시 기간대로 유지. PIN을 바꾸면 기존 로그인은 모두 풀림)

# =====================================================================

esc = discord.utils.escape_markdown


# ---------- 로그 ----------
def now_kst() -> datetime:
    return datetime.now(KST)


def who(user) -> str:
    return f"{user} ({user.id})" if user else "-"


# 콘솔(cmd)은 한글 글꼴이 안 나올 수 있어 화면에는 영어로만 찍고, 파일 로그에는 한글 전체 내용을 남김
EVENT_EN = {
    "봇 시작": "bot started", "운영 시작": "service resumed", "점검 시작": "maintenance started",
    "점검중 거부": "rejected (maintenance)", "명령어": "command", "명령어 오류": "command error",
    "최초 등록": "nickname registered", "닉네임 변경": "nickname changed", "닉네임 삭제": "nickname deleted",
    "닉네임 중복 거부": "nickname duplicate rejected",
    "칭호 요청": "title requested", "칭호 임명": "title appointed", "임명 오류": "appoint error",
    "칭호 거부(동결중)": "title rejected (cooldown)", "칭호 거부(동맹)": "title rejected (alliance)", "칭호 거부(다른 작업중)": "title rejected (device busy)",
    "자동 시작": "auto start", "자동 시작 오류": "auto start error", "자동 시작 완료": "auto start done",
    "동결 해제": "cooldown cleared", "언어 설정": "language set", "동맹 변경": "alliance changed", "칭호 반납 요청": "title return requested", "칭호 반납": "title returned", "반납 오류": "return error", "메시지 삭제": "message deleted", "메시지 삭제 실패": "message delete failed", "내무장관 임명": "minister appointed", "내무장관 해제": "minister dismissed",
    "내무장관 오류": "minister error", "파일 재로드": "file reloaded", "파일 오류": "file error",
    "웹 PIN 설정": "web PIN set", "초대 코드 오류": "invite code wrong", "동맹 지정": "alliance set by admin", "초대 생성": "invite created", "초대 취소": "invite cancelled", "변경 요청": "change requested", "변경 요청 실패": "change request failed",
    "변경 거절": "change rejected", "삭제 요청": "delete requested", "삭제 거절": "delete rejected", "웹 계정 연결": "web account linked", "웹 계정 연결 실패": "web account link failed", "웹 시작": "web started", "웹 시작 오류": "web start error", "웹 등록": "web registered",
    "웹 로그인": "web login", "웹 로그인 실패": "web login failed", "웹 차단": "web blocked", "웹 오류": "web error",
}


def log(event: str, user=None, detail: str = ""):
    """logs/log_YYMMDD.txt 에 한 줄 추가 (매번 열고 닫아서 날짜가 바뀌면 자동으로 새 파일)"""
    now = now_kst()
    line = f"[{now:%Y-%m-%d %H:%M:%S}] {event} | {who(user)} | {detail}\n"
    uid = f"user {user.id}" if user else "-"
    utc = now.astimezone(timezone.utc)
    print(f"[{utc:%Y-%m-%d %H:%M:%S} UTC] {EVENT_EN.get(event, 'event')} | {uid} | see log file")
    try:
        LOG_DIR.mkdir(exist_ok=True)
        with open(LOG_DIR / f"log_{now:%y%m%d}.txt", "a", encoding="utf-8") as f:
            f.write(line)
    except OSError as e:
        print(f"[warn] failed to write log file: {e!r}")


def in_maintenance() -> bool:
    t = now_kst().time()
    return t >= MAINT_START or t < MAINT_END


def maint_blocked(interaction: discord.Interaction) -> bool:
    return in_maintenance() and interaction.user.id != ADMIN_ID


async def reject_maintenance(interaction: discord.Interaction) -> bool:
    """점검 시간이면 안내하고 True"""
    if not maint_blocked(interaction):
        return False
    log("점검중 거부", interaction.user)
    await interaction.response.send_message(tr(lang_of(interaction), "maint"), ephemeral=True)
    return True


# ---------- ADB ----------
device: adbutils.AdbDevice | None = None


def ensure_device() -> adbutils.AdbDevice:
    """연결 상태 확인. 끊겼으면 재연결하고 ADBKeyboard를 다시 기본 키보드로 지정"""
    global device
    if device is not None:
        try:
            if device.shell("echo ok", timeout=5).strip() == "ok":
                return device
        except Exception:
            pass
    if ":" in SERIAL:
        adbutils.adb.disconnect(SERIAL, raise_error=False)
        adbutils.adb.connect(SERIAL, timeout=10)
    d = adbutils.adb.device(serial=SERIAL)
    d.shell(f"ime enable {ADB_IME}")
    d.shell(f"ime set {ADB_IME}")
    device = d
    return d


def tap_key(d: adbutils.AdbDevice, key: str, size: tuple[int, int]):
    w, h = size
    nx, ny = KEYS[key]
    d.click(round(nx / 10000 * w), round(ny / 10000 * h))


def type_text(d: adbutils.AdbDevice, text: str):
    """입력칸 비우고 입력 (한글·일본어·이모지 모두 가능)"""
    d.shell("am broadcast -a ADB_CLEAR_TEXT")
    time.sleep(0.2)
    b64 = base64.b64encode(text.encode("utf-8")).decode()
    d.shell(f"am broadcast -a ADB_INPUT_B64 --es msg {b64}")


def grab_png(d: adbutils.AdbDevice) -> bytes:
    buf = io.BytesIO()
    d.screenshot().save(buf, "PNG")
    return buf.getvalue()


def do_appoint_legacy(title_no: int, nickname: str, dismiss: list[int] = ()):
    """dismiss 칭호들을 먼저 해제하고(키 - R - 백스페이스) 임명 실행. title_no가 0이면 해제만"""
    d = ensure_device()
    size = tuple(d.window_size())  # 현재 화면 방향 기준 크기 (스크린샷보다 훨씬 빠름)
    steps = []
    for k in dismiss:
        steps += [(f"K{k}", 1.0)] + DISMISS_AFTER_KEY
    if title_no:
        steps += APPOINT_STEPS
    for step, wait in steps:
        if step == "TITLE":
            tap_key(d, str(title_no), size)
        elif step.startswith("K"):
            tap_key(d, step[1:], size)
        elif step == "TYPE":
            type_text(d, nickname)
        else:
            tap_key(d, step, size)
        time.sleep(wait)


_screen = None


def get_screen(d):
    global _screen
    if _screen is None:
        _screen = screen.Screen(
            GAME_PACKAGE, launch_game, lambda: run_macro(SETUP_MACRO), lambda text: type_text(ensure_device(), text),
            lambda x, y: ensure_device().click(x, y), lambda e, t="": log(e, detail=t), BASE)
    _screen.d = d
    _screen.fix_ime = lambda: fix_ime(d)
    return _screen


def fix_ime(d) -> str:
    """ADBKeyboard가 죽었거나 기본 키보드에서 풀렸으면 다시 지정. 점검 결과 문구를 돌려줌"""
    cur = (d.shell("settings get secure default_input_method", timeout=8) or "").strip()
    d.shell(f"ime enable {ADB_IME}", timeout=8)
    d.shell(f"ime set {ADB_IME}", timeout=8)
    return f"기존 키보드 {cur or '?'} → {ADB_IME} 로 재지정"


def do_appoint_guarded(title_no: int, nickname: str, dismiss: list[int] = ()):
    """화면을 확인하면서 임명/해제: Idle 보장 → 단계마다 기대 화면 확인 → 끝나고 슬롯이 실제로 바뀌었는지 확인"""
    d = ensure_device()
    sc = get_screen(d)
    sc.ensure_idle()
    size = tuple(d.window_size())
    laps, t_last = [], [time.perf_counter()]

    def lap(name):  # 단계별 소요 시간 기록 (끝나거나 실패했을 때 로그 한 줄로 남김)
        now = time.perf_counter()
        laps.append(f"{name} {now - t_last[0]:.1f}s")
        t_last[0] = now

    done_dismiss = []  # 게임에서 실제로 해제가 확인된 칭호 (뒤 단계가 실패해도 기록 정리에 씀)
    try:
        for k in dismiss:  # 먼저 해제: [칭호 키] - R - 닫기 (Idle 확인은 위에서, 칸 검증이 그 다음 칸 전에 이미 함)
            tap_key(d, str(k), size)
            hit = sc.expect({"POPUP_HOLDER", "POPUP_EMPTY"}, 4)
            if hit is None:
                raise screen.ScreenError(f"{NAME_ALL[k]} 창이 열리지 않았어요")
            if hit[0] == "POPUP_HOLDER":
                tap_key(d, "R", size)
                hit = sc.expect({"POPUP_EMPTY", "IDLE"}, 4)  # 해제 뒤 창이 남는지/저절로 닫혔는지 확인
            if hit and hit[0] != "IDLE":
                tap_key(d, "BS", size)  # 창이 남아 있을 때만 닫기 (Idle에서 누르면 한 단계 뒤로 가버림)
            if not sc.wait_slot(k, empty=True, timeout=6):
                raise screen.ScreenError(f"{NAME_ALL[k]} 해제가 화면에서 확인되지 않았어요")
            done_dismiss.append(k)
        lap("Idle확인·해제")
        if not title_no:
            return
        if not done_dismiss:  # 해제를 했다면 마지막 칸 검증이 Idle을 이미 확인함
            sc.ensure_idle()
        before = screen.vision.to_gray(sc.grab())
        was_empty = screen.vision.slot_empty(before, title_no)
        tap_key(d, str(title_no), size)
        hit = sc.expect({"POPUP_EMPTY", "POPUP_HOLDER"}, 4)
        if hit is None:
            raise screen.ScreenError(f"{NAME_ALL[title_no]} 임명 창이 열리지 않았어요")
        st, (_found, detail) = hit
        # 칸이 비어 있든, 다른 분이 쓰고 있든(최소 점유 시간이 지났다면) '칭호 임명' 버튼을 눌러 임명함
        btn = "appoint_btn" if st == "POPUP_EMPTY" else "appoint_btn_holder"
        sc.tap(*detail[st][btn][1])
        if sc.expect({"SEARCH"}, 4) is None:
            raise screen.ScreenError("지휘관 검색 창이 열리지 않았어요")
        lap("창 열기")
        tap_input = lambda: tap_key(d, "T", size)
        tap_search = lambda: tap_key(d, "E", size)
        sc.type_nick(nickname, tap_input)
        lap("닉네임 입력")
        tap_search()
        res = sc.wait_search(8.0)
        if res is None:  # 느린 경우 한 번 더
            tap_search()
            res = sc.wait_search(8.0)
        if res == "noresult":
            if sc.canary_check(tap_input, tap_search):
                raise screen.PlayerNotFound(nickname)
            raise screen.SearchBroken("검색이 제대로 되지 않아요 (자슬론도 검색되지 않음)")
        if res is None:
            raise screen.SearchBroken("검색 결과 화면이 8초 안에 나오지 않았어요")
        lap("검색")
        tap_key(d, "F", size)
        if sc.expect({"CONFIRM"}, 4) is None:
            raise screen.ScreenError("임명 확인 창이 열리지 않았어요")
        lap("확인창")
        tap_key(d, "C", size)
        time.sleep(0.5)
        # Idle이 될 때까지 폴링. 창이 남아 있는 화면이 2프레임 연속 보이면 그때 바로 뒤로가기 (최대 3번, 1.5초 간격).
        # Idle에서 뒤로가기를 누르면 한 단계 뒤로 가버리므로, 창 화면이 확실히 보일 때만 누름
        stuck, bs_n, last_bs, end = 0, 0, 0.0, time.time() + 12
        while time.time() < end:
            found, _ = screen.vision.classify(sc.grab())
            if "IDLE" in found:
                break
            stuck = stuck + 1 if found & {"SEARCH", "SEARCH_NORESULT", "POPUP_EMPTY", "POPUP_HOLDER", "CONFIRM"} else 0
            if stuck >= 2 and bs_n < 3 and time.time() - last_bs > 1.5:
                tap_key(d, "BS", size)
                bs_n, last_bs, stuck = bs_n + 1, time.time(), 0
            time.sleep(0.25)
        lap("Idle 복귀")
        if was_empty:
            ok = sc.wait_slot(title_no, empty=False, timeout=6)
        else:  # 기존 보유자가 있던 칸: 이름이 바뀌었는지로 확인
            ok = sc.wait_slot_changed(title_no, before, timeout=6)
        lap("슬롯 검증")
        if not ok:
            raise screen.ScreenError(f"{NAME_ALL[title_no]} 임명이 화면에서 확인되지 않았어요")
    except Exception as e:
        e.dismissed = list(done_dismiss)
        if isinstance(e, screen.ScreenError):
            sc.cleanup()
        raise
    finally:
        log("임명 단계 시간", detail=" / ".join(laps))


def do_appoint(title_no: int, nickname: str, dismiss: list[int] = ()):
    """dismiss 칭호들을 먼저 해제하고 임명 실행. title_no가 0이면 해제만. 화면 인식이 켜져 있으면 화면을 보며 진행"""
    if SCREEN_GUARD:
        return do_appoint_guarded(title_no, nickname, dismiss)
    return do_appoint_legacy(title_no, nickname, dismiss)


def _rotate(x, y, W, H, rot):
    """세로 원본 좌표 → 현재 화면 방향 좌표"""
    if rot == 1:
        return y, W - x
    if rot == 2:
        return W - x, H - y
    if rot == 3:
        return H - y, x
    return x, y


def macro_points(macro: str, size: tuple[int, int], rot: int | None = None) -> list[tuple[int, int]]:
    """매크로의 touch 좌표들을 현재 화면 크기·방향에 맞는 픽셀 좌표로 변환 (클릭·미리보기 공용)"""
    lines = macro.split("\r")
    _, W, H = lines[0].split()
    W, H = int(W), int(H)
    w, h = size
    if rot is None:
        # 매크로 좌표는 회전 없이 현재 화면 크기에 비율로 맞춤 (필요하면 MACRO_ROT=1~3으로 강제 회전)
        rot = int(os.environ.get("MACRO_ROT") or 0)
    pts = []
    for line in lines[1:]:
        cmd, *args = line.split()
        if cmd == "touch":
            x, y = _rotate(int(args[0]), int(args[1]), W, H, rot)
            rw, rh = (W, H) if rot in (0, 2) else (H, W)  # 회전 후 매크로 좌표계 크기
            pts.append((round(x / rw * w), round(y / rh * h)))
    return pts


def run_macro(macro: str):
    d = ensure_device()
    pts = iter(macro_points(macro, tuple(d.window_size())))
    for line in macro.split("\r")[1:]:
        cmd, *args = line.split()
        if cmd == "wait":
            time.sleep(int(args[0]) / 1000)
        elif cmd == "touch":
            d.click(*next(pts))


def launch_game():
    out = ensure_device().shell(f"monkey -p {GAME_PACKAGE} -c android.intent.category.LAUNCHER 1")
    if "No activities found" in out or "aborted" in out:
        raise RuntimeError(f"게임 실행 실패 (패키지명 확인): {out.strip()[:200]}")


def screenshot_png() -> bytes:
    return grab_png(ensure_device())


try:
    ensure_device()
except Exception as e:
    print(f"[info] emulator not ready yet (normal while booting), will retry later: {e!r}")


# ---------- 데이터 ----------
class JsonStore:
    """JSON 파일 저장소. 파일이 밖에서 수정되면(관리자 직권 수정) 다음 접근 때 다시 읽음"""

    def __init__(self, path: Path):
        self.path = path
        self.data: dict = {}
        self.mtime: int | None = None

    def get(self) -> dict:
        try:
            m = self.path.stat().st_mtime_ns
        except FileNotFoundError:
            self.data, self.mtime = {}, None
            return self.data
        if m != self.mtime:
            try:
                self.data = json.loads(self.path.read_text("utf-8") or "{}")
                if self.mtime is not None:
                    log("파일 재로드", detail=f"{self.path.name} 외부 수정 반영")
            except json.JSONDecodeError as e:
                log("파일 오류", detail=f"{self.path.name} 형식이 잘못돼 이전 내용 유지: {e}")
            self.mtime = m
        return self.data

    def save(self):
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=2), "utf-8")
        tmp.replace(self.path)
        self.mtime = self.path.stat().st_mtime_ns


users = JsonStore(USERS_FILE)    # {"유저ID": {"nickname": "...", "discord": "..."}}  (예전 형식 "유저ID": "닉네임"도 읽음)
titles = JsonStore(TITLES_FILE)  # {"칭호번호": {"uid", "nickname", "at"}}
langs = JsonStore(BASE / "langs.json")  # {"유저ID": "ko" | "en"}  (/languages 로 고른 언어)

try:
    LANG_TEXT = json.loads((BASE / "lang.json").read_text("utf-8"))
except (OSError, json.JSONDecodeError) as e:
    raise SystemExit(f"lang.json을 읽을 수 없어요 (bot.py와 같은 폴더에 있어야 해요): {e}")


def tr(lang: str, key: str, default: str | None = None, **kw) -> str:
    """lang.json에서 문구를 꺼냄. 해당 언어에 없으면 영어, 그것도 없으면 default/키 이름"""
    text = LANG_TEXT.get(lang, {}).get(key) or LANG_TEXT.get("en", {}).get(key)
    if text is None:
        return default if default is not None else key
    return text.format_map(kw) if kw else text


def lang_of(interaction: discord.Interaction) -> str:
    """/languages 로 고른 언어. 안 골랐으면 디스코드 앱 언어가 한국어면 한국어, 번체 중국어(zh-TW)면 대만어, 일본어면 일본어, 나머지는 영어"""
    saved = langs.get().get(str(interaction.user.id))
    if saved in LANG_TEXT:
        return saved
    loc = str(interaction.locale)
    return "ko" if loc.startswith("ko") else "zh" if loc == "zh-TW" else "ja" if loc.startswith("ja") else "en"


def tn(lang: str, title_no: int) -> str:
    return tr(lang, f"title.{title_no}", default=NAME_ALL.get(title_no, str(title_no)))


LANG_TZ = {"en": (timezone.utc, "UTC"), "zh": (timezone(timedelta(hours=8)), "TST"), "ja": (timezone(timedelta(hours=9)), "JST")}  # 한국어 외 언어별 표시 시간대


def at_text(lang: str, at: str) -> str:
    """titles.json의 시각(KST 문자열)을 영어는 UTC, 대만어는 TST(UTC+8)로 바꿔서 표시"""
    if lang not in LANG_TZ:
        return at
    tz, name = LANG_TZ[lang]
    try:
        t = datetime.strptime(at, "%Y-%m-%d %H:%M:%S").replace(tzinfo=KST)
    except ValueError:
        return at
    return f"{t.astimezone(tz):%Y-%m-%d %H:%M:%S} {name}"


def alliance_label(lang: str, a: str) -> str:
    return tr(lang, f"alliance.{a}", default=a)
device_job: str | None = None       # 지금 에뮬레이터에 키 입력 중인 작업 (없으면 None)


def claim_device(job: str) -> bool:
    """키 입력 작업 시작. 다른 작업 중이면 기다리지 않고 False (await 없이 처리해 동시 요청 차단)"""
    global device_job
    if device_job:
        return False
    device_job = job
    return True


def release_device():
    global device_job
    device_job = None


def device_busy_msg(lang: str = "ko") -> str:
    return tr(lang, "busy.device")


def cooldown_for(title_no: int) -> int:
    return COOLDOWN_BY_TITLE.get(title_no, COOLDOWN)


def norm(nick: str) -> str:
    return nick.strip().casefold()


def nick_of(entry) -> str | None:
    """users.json 항목에서 인게임 닉네임 꺼내기 (예전 문자열 형식도 지원)"""
    if isinstance(entry, dict):
        return entry.get("nickname")
    return entry


def discord_name(user) -> str:
    return f"{user.display_name} (@{user.name})"


def alliance_of(entry) -> str | None:
    return entry.get("alliance") if isinstance(entry, dict) else None


def clean_alliance(raw) -> str | None:
    """동맹 이름 정리: 앞뒤·중복 공백 제거, 1~12자, 대괄호·제어문자 불가 (동맹 목록은 따로 없고 관리자가 정하는 이름을 그대로 씀)"""
    s = " ".join(str(raw or "").split())
    return s if 1 <= len(s) <= 12 and not re.search(r"[\[\]<>@`*_~|\x00-\x1f]", s) else None


async def alliance_autocomplete(interaction: discord.Interaction, current: str):
    """이미 쓰이는 동맹 이름을 추천 (새 이름도 그냥 입력하면 됨)"""
    seen = {a for e in users.get().values() if (a := alliance_of(e))} | {v.get("alliance") for v in invites.get().values()}
    return [app_commands.Choice(name=a, value=a) for a in sorted(x for x in seen if x) if current.lower() in a.lower()][:25]


def set_user(uid: str, nickname: str, user=None, alliance: str | None = None):
    """동맹은 새로 정하지 않으면 기존 값 유지. 웹 PIN 등 다른 항목도 유지 (웹 사용자는 user=None)"""
    old = users.get().get(uid)
    entry = dict(old) if isinstance(old, dict) else {}
    entry["nickname"] = nickname
    if user is not None:
        entry["discord"] = discord_name(user)
    alliance = alliance or alliance_of(old)
    if alliance:
        entry["alliance"] = alliance
    users.get()[uid] = entry
    users.save()


def rename_in_titles(uid: str, nickname: str):
    """보유 중인 칭호 기록의 닉네임도 같이 갱신"""
    for h in titles.get().values():
        if isinstance(h, dict) and h.get("uid") == uid:
            h["nickname"] = nickname
    titles.save()


def refresh_discord_name(uid: str, user):
    """디스코드 이름이 바뀌었거나 예전 형식이면 최신으로 갱신"""
    entry = users.get().get(uid)
    nick = nick_of(entry)
    if nick is not None and not (isinstance(entry, dict) and entry.get("discord") == discord_name(user)):
        set_user(uid, nick, user)


def nick_owner(nick: str, exclude_uid: str) -> str | None:
    """같은 닉네임(대소문자 무시)을 쓰는 다른 유저ID"""
    return next((u for u, e in users.get().items() if u != exclude_uid and norm(nick_of(e) or "") == norm(nick)), None)


def held_title(uid: str) -> int | None:
    return next((int(n) for n, h in titles.get().items() if h and uid and h.get("uid") == uid), None)


def forget_dismissed(e: BaseException, actor) -> list[int]:
    """임명이 중간에 실패했어도 게임에서 이미 해제된 칭호는 titles.json에서 지움. 지운 칭호 번호들을 돌려줌"""
    ks = [k for k in getattr(e, "dismissed", []) if titles.get().get(str(k))]
    if ks:
        for k in ks:
            titles.get().pop(str(k), None)
        titles.save()
        log("기록 정리(부분 성공)", actor, "해제 확인된 칭호 기록 삭제: " + ", ".join(NAME_ALL[k] for k in ks))
    return ks


def valid_pin(pin: str) -> bool:
    return bool(re.fullmatch(r"[0-9]{4}", pin or ""))


def hash_pin(pin: str) -> str:
    """웹 PIN은 원문 대신 솔트+해시로만 저장"""
    salt = secrets.token_hex(8)
    return f"{salt}${hashlib.pbkdf2_hmac('sha256', pin.encode(), bytes.fromhex(salt), 100_000).hex()}"


def check_pin(entry, pin: str) -> bool:
    stored = entry.get("pin") if isinstance(entry, dict) else None
    if not stored or "$" not in stored:
        return False
    salt, h = stored.split("$", 1)
    return hmac.compare_digest(hashlib.pbkdf2_hmac("sha256", pin.encode(), bytes.fromhex(salt), 100_000).hex(), h)


def busy_message(title_no: int, uid: str | None = None, lang: str = "ko") -> str | None:
    # 동결 만료 시각은 titles.json의 "until"에 저장 (재시작해도 유지, 기록을 지우면 동결도 풀림)
    entry = titles.get().get(str(title_no)) or {}
    if uid and entry.get("uid") == uid:  # 본인이 가진 칭호면 start_appoint가 따로 안내
        return None
    left = entry.get("until", 0) - time.time()
    if left <= 0:
        return None
    m, s = divmod(math.ceil(left), 60)
    return tr(lang, "busy.title", title=tn(lang, title_no), m=m, s=s)


def deny_reason(interaction: discord.Interaction) -> str | None:
    """길드원이 아니면 거절 사유 반환"""
    lang = lang_of(interaction)
    if interaction.guild is None or not isinstance(interaction.user, discord.Member):
        return tr(lang, "deny.guild_only")
    if GUILD_ID and interaction.guild.id != GUILD_ID:
        return tr(lang, "deny.wrong_guild")
    if MEMBER_ROLE_ID and interaction.user.id != ADMIN_ID and interaction.user.get_role(MEMBER_ROLE_ID) is None:
        return tr(lang, "deny.role")
    return None


async def notify_admin(text: str, png: bytes | None = None) -> bool:
    try:
        admin = await bot.fetch_user(ADMIN_ID)
        extra = {"file": discord.File(io.BytesIO(png), "result.png")} if png else {}
        await admin.send(text, **extra)
        return True
    except discord.HTTPException:
        return False


# ---------- 임명 처리 (디스코드·웹 공용) ----------
SLOW_NOTICE_SEC = float(os.environ.get("SLOW_NOTICE_SEC") or 25)  # 이 시간이 지나도 안 끝나면 "조금 더 걸려요" 안내


async def run_with_slow_notice(fn, args: tuple, progress, lang: str):
    """fn(*args)를 스레드에서 실행. SLOW_NOTICE_SEC 안에 안 끝나면 유저에게 지연 안내를 한 번 더 보냄 (작업은 계속 진행)"""
    task = asyncio.ensure_future(asyncio.to_thread(fn, *args))
    try:
        return await asyncio.wait_for(asyncio.shield(task), SLOW_NOTICE_SEC)
    except asyncio.TimeoutError:
        try:
            await progress(tr(lang, "appoint.slow", default="⏱ 평소보다 조금 걸리고 있어! 잠깐만 더 기다려 줘~"))
        except Exception as e:  # 안내 실패가 작업을 막으면 안 됨
            log("지연 안내 실패", detail=repr(e))
        return await task


async def appoint_flow(uid: str, title_no: int, lang: str, actor, progress) -> str:
    """칭호 임명. 거절·완료·오류 안내 문구를 돌려줌. progress: 키 입력 직전에 진행 안내를 보내는 함수(코루틴)
    actor: 로그·관리자 알림에 남길 사람 (디스코드 유저 또는 WebUser)"""
    name = TITLE_NAMES[title_no]  # 로그·관리자 알림용(한글)
    tname = tn(lang, title_no)
    nickname = nick_of(users.get().get(uid))
    if nickname is None:  # 관리자가 그 사이 정보를 지운 경우
        return tr(lang, "appoint.no_nick")
    held = held_title(uid)
    if held == MINISTER_NO and uid != str(ADMIN_ID):  # 내무장관은 관리자만 임명·해제. 관리자 본인은 다른 칭호를 누르면 내무장관을 내려놓고 진행
        return tr(lang, "appoint.minister_locked")
    if held == title_no:
        return tr(lang, "appoint.already", title=tname)
    if not alliance_of(users.get().get(uid)):  # 동맹이 등록돼 있지 않으면 신청 불가 (반납은 가능)
        log("칭호 거부(동맹)", actor, f"{name} / 동맹 {alliance_of(users.get().get(uid)) or '미등록'}")
        return tr(lang, "alliance.blocked")
    if held in COOLDOWN_BY_TITLE:  # 최소 홀드 시간 동안은 다른 칭호로 못 바꿈
        left = (titles.get().get(str(held)) or {}).get("until", 0) - time.time()
        if left > 0:
            m, s_ = divmod(math.ceil(left), 60)
            return tr(lang, "appoint.hold", title=tn(lang, held), m=m, s=s_)
    if msg := busy_message(title_no, uid, lang):
        log("칭호 거부(동결중)", actor, name)
        return msg
    if not claim_device(f"{name} 임명"):
        log("칭호 거부(다른 작업중)", actor, f"{name} / 진행중 {device_job}")
        return device_busy_msg(lang)

    extra = tr(lang, "appoint.dismiss_extra", held=tn(lang, held)) if held else ""
    log("칭호 요청", actor, f"{name} / 닉네임 {nickname}" + (f" / 기존 {NAME_ALL[held]} 해제" if held else ""))
    try:
        await progress(tr(lang, "appoint.progress", title=tname, nick=esc(nickname), extra=extra))
        await run_with_slow_notice(do_appoint, (title_no, nickname, [held] if held else []), progress, lang)
    except (screen.PlayerNotFound if screen else ()) as e:  # 자슬론은 검색되는데 이 닉네임만 안 나옴
        log("임명 불가(검색 안 됨)", actor, f"{name} / 닉네임 {nickname}")
        forget_dismissed(e, actor)
        return tr(lang, "appoint.notfound", nick=esc(nickname))
    except Exception as e:
        log("임명 오류", actor, f"{name} / 닉네임 {nickname} / {e!r}")
        cleared = forget_dismissed(e, actor)
        await notify_admin(f"⚠️ 임명 오류\n유저: {actor} ({actor.id})\n"
                           f"칭호: {name} / 닉네임: {nickname}\n"
                           + (f"기존 칭호 {NAME_ALL[held]} 해제 단계 포함: "
                              + ("해제는 게임에서 확인되어 titles.json에서 지웠어요\n" if cleared
                                 else "해제 여부 미확인 (titles.json 확인 필요)\n") if held else "")
                           + f"오류: {e!r}")
        return tr(lang, "appoint.error")
    finally:
        release_device()

    done_at = time.time()
    data = titles.get()
    if held:
        data.pop(str(held), None)  # 스스로 내려놓은 칭호는 바로 다른 분이 쓸 수 있게
    data[str(title_no)] = {"uid": uid, "nickname": nickname, "at": f"{now_kst():%Y-%m-%d %H:%M:%S}",
                           "until": int(done_at + cooldown_for(title_no))}  # 완료 시점부터 동결 (기본 5분, 4·5번은 20분)
    titles.save()
    log("칭호 임명", actor, f"{name} / 닉네임 {nickname}")
    return tr(lang, "appoint.done", title=tname, until=int(done_at + cooldown_for(title_no)))


async def return_flow(uid: str, lang: str, actor, progress) -> str:
    """가진 칭호 반납: [칭호 키] - R - 백스페이스. 반납한 칭호는 바로 다른 분이 쓸 수 있음 (홀드 시간도 풀림)"""
    held = held_title(uid)
    if held == MINISTER_NO:
        return tr(lang, "return.minister_locked")
    if not held:
        return tr(lang, "return.none")
    name = NAME_ALL[held]  # 로그·관리자 알림용(한글)
    tname = tn(lang, held)
    if not claim_device(f"{name} 반납"):
        log("칭호 거부(다른 작업중)", actor, f"{name} 반납 / 진행중 {device_job}")
        return device_busy_msg(lang)
    log("칭호 반납 요청", actor, name)
    try:
        await progress(tr(lang, "return.progress", title=tname))
        await run_with_slow_notice(do_appoint, (0, "", [held]), progress, lang)
    except Exception as e:
        log("반납 오류", actor, f"{name} / {e!r}")
        await notify_admin(f"⚠️ 칭호 반납 오류\n유저: {actor} ({actor.id})\n칭호: {name}\n오류: {e!r}")
        return tr(lang, "return.error")
    finally:
        release_device()
    titles.get().pop(str(held), None)
    titles.save()
    log("칭호 반납", actor, name)
    return tr(lang, "return.done", title=tname)


async def reply(interaction: discord.Interaction, text: str):
    """본인에게만 보이는 안내 (첫 응답이면 response, 이미 응답했으면 followup)"""
    if interaction.response.is_done():
        await interaction.followup.send(text, ephemeral=True)
    else:
        await interaction.response.send_message(text, ephemeral=True)


async def start_appoint(interaction: discord.Interaction, title_no: int):
    # 진행·결과 안내는 본인에게만 보이게 (채널 도배 방지)
    uid = str(interaction.user.id)
    refresh_discord_name(uid, interaction.user)
    await reply(interaction, await appoint_flow(uid, title_no, lang_of(interaction), interaction.user,
                                                lambda t: reply(interaction, t)))


async def start_return(interaction: discord.Interaction):
    await reply(interaction, await return_flow(str(interaction.user.id), lang_of(interaction), interaction.user,
                                               lambda t: reply(interaction, t)))


HAS_MODAL_SELECT = hasattr(discord.ui, "Label")  # 창 안에 선택 목록 지원 (discord.py 2.6 이상)


class NicknameModal(discord.ui.Modal):
    def __init__(self, title_no: int | None = None, old: str | None = None, old_alliance: str | None = None,
                 lang: str = "ko"):
        super().__init__(title=tr(lang, "modal.title_edit" if old else "modal.title_new"))
        self.title_no, self.lang, self.alliance = title_no, lang, None
        ph = tr(lang, "modal.nick_ph_old", old=old) if old else tr(lang, "modal.nick_ph_new")
        # 동맹은 초대 코드가 처음 정하고, 이후 변경은 관리자 승인 (정보 변경 창에서 직접 입력). 첫 등록 창은 관리자 본인만 씀
        self.nick = discord.ui.TextInput(
            label=tr(lang, "modal.nick_label_edit_legacy" if old else "modal.nick_label_new"),
            placeholder=ph, min_length=1, max_length=30)
        self.add_item(self.nick)
        self.alliance = discord.ui.TextInput(
            label=tr(lang, "modal.alliance_label"), placeholder=tr(lang, "modal.alliance_ph"),
            default=old_alliance, min_length=1, max_length=12)
        self.add_item(self.alliance)

    async def on_submit(self, interaction: discord.Interaction):
        if await reject_maintenance(interaction):
            return
        lang = self.lang
        name = self.nick.value.strip()
        uid = str(interaction.user.id)
        data = users.get()
        old = nick_of(data.get(uid))

        if not name:
            return await interaction.response.send_message(tr(lang, "nick.empty"), ephemeral=True)

        if owner := nick_owner(name, uid):  # 다른 사람이 이미 등록한 닉네임
            oe = data.get(owner)
            if old is None and owner.startswith("web:") and isinstance(oe, dict) and oe.get("pin"):
                # 웹으로 먼저 가입한 본인일 수 있음: 웹 PIN을 맞히면 디스코드와 연결
                return await interaction.response.send_message(
                    tr(lang, "link.prompt", nick=esc(name)), view=LinkView(owner, self.title_no, lang), ephemeral=True)
            log("닉네임 중복 거부", interaction.user, f"{name} (기존 사용자 {owner})")
            await interaction.response.send_message(tr(lang, "nick.dup", nick=esc(name)), ephemeral=True)
            await notify_admin(f"⚠️ 닉네임 중복 시도\n닉네임: {esc(name)}\n"
                               f"시도한 유저: {interaction.user.mention} ({uid})\n"
                               f"이미 등록한 유저: <@{owner}> ({owner})\n"
                               f"잘못 선점된 거라면 users.json에서 해당 줄을 지우면 돼요.")
            return

        if old is None:  # 새 사용자
            alliance = clean_alliance(self.alliance.value)
            if not alliance:
                return await interaction.response.send_message(tr(lang, "alliance.required_register"), ephemeral=True)
            set_user(uid, name, interaction.user, alliance)
            log("최초 등록", interaction.user, f"{name} / 동맹 {alliance}")
            if self.title_no is None:
                return await interaction.response.send_message(
                    tr(lang, "reg.done", nick=esc(name), alliance=alliance_label(lang, alliance)), ephemeral=True)
            return await start_appoint(interaction, self.title_no)  # 칭호를 누르다 온 경우 바로 임명

        old_alliance = alliance_of(data.get(uid))
        new_alliance = clean_alliance(self.alliance.value)
        if not new_alliance:
            return await interaction.response.send_message(tr(lang, "alliance.required_register"), ephemeral=True)
        if old == name and old_alliance == new_alliance:
            return await interaction.response.send_message(tr(lang, "info.nochange"), ephemeral=True)
        refresh_discord_name(uid, interaction.user)
        await interaction.response.send_message(
            await request_change(uid, name, new_alliance, interaction.user, lang), ephemeral=True)


INVITE_FAIL = None  # 디스코드 초대 코드 입력 실패 제한 (아래 RateLimit 정의 뒤에서 만듦)


class InviteModal(discord.ui.Modal):
    """처음 등록: 관리자가 /초대 로 만든 코드를 입력. 닉네임·동맹은 코드에 정해져 있음"""

    def __init__(self, title_no: int | None, lang: str = "ko"):
        super().__init__(title=tr(lang, "invite.title"))
        self.title_no, self.lang = title_no, lang
        self.code = discord.ui.TextInput(label=tr(lang, "invite.label"), placeholder=tr(lang, "invite.ph"),
                                         min_length=4, max_length=20)
        self.add_item(self.code)

    async def on_submit(self, interaction: discord.Interaction):
        if await reject_maintenance(interaction):
            return
        global INVITE_FAIL
        INVITE_FAIL = INVITE_FAIL or RateLimit(5, 15 * 60)
        lang, uid = self.lang, str(interaction.user.id)
        if uid in users.get():
            return await interaction.response.send_message(tr(lang, "alliance.already"), ephemeral=True)
        if sec := INVITE_FAIL.left(uid):
            return await interaction.response.send_message(
                tr(lang, "web.err.locked", m=max(1, math.ceil(sec / 60))), ephemeral=True)
        key, inv = find_invite(self.code.value)
        if not inv:
            INVITE_FAIL.hit(uid)
            log("초대 코드 오류", interaction.user, "디스코드 첫 등록")
            return await interaction.response.send_message(tr(lang, "web.err.invite"), ephemeral=True)
        name, alliance = inv["nickname"], inv["alliance"]
        owner = nick_owner(name, uid)
        if owner and owner.startswith("web:") and isinstance(users.get().get(owner), dict):
            # 웹으로 먼저 가입한 본인: 관리자가 만든 코드가 본인 확인이라 PIN 없이 디스코드와 연결 (웹 PIN·보유 칭호는 그대로)
            INVITE_FAIL.clear(uid)
            entry = link_web_account(owner, interaction.user)
            entry["alliance"] = alliance
            users.save()
            invites.get().pop(key, None)
            invites.save()
            if self.title_no is None:
                return await interaction.response.send_message(
                    tr(lang, "link.done", nick=esc(name), alliance=alliance_label(lang, alliance))
                    + "\n\n" + tr(lang, "legal.join", base=LEGAL_BASE), ephemeral=True)
            await reply(interaction, tr(lang, "legal.join", base=LEGAL_BASE))  # 가입 직후 약관 안내 (본인에게만)
            return await start_appoint(interaction, self.title_no)
        if owner:  # 초대를 만든 뒤 같은 닉네임이 등록된 경우
            log("닉네임 중복 거부", interaction.user, f"{name} (초대 코드 등록, 기존 사용자 {owner})")
            return await interaction.response.send_message(tr(lang, "nick.dup", nick=esc(name)), ephemeral=True)
        INVITE_FAIL.clear(uid)
        set_user(uid, name, interaction.user, alliance)
        invites.get().pop(key, None)  # 일회용
        invites.save()
        log("최초 등록", interaction.user, f"{name} / 동맹 {alliance} (초대 코드)")
        if self.title_no is None:
            return await interaction.response.send_message(
                tr(lang, "reg.done", nick=esc(name), alliance=alliance_label(lang, alliance))
                + "\n\n" + tr(lang, "legal.join", base=LEGAL_BASE), ephemeral=True)
        await reply(interaction, tr(lang, "legal.join", base=LEGAL_BASE))  # 가입 직후 약관 안내 (본인에게만)
        await start_appoint(interaction, self.title_no)  # 칭호를 누르다 온 경우 바로 임명


class AllianceView(discord.ui.View):
    """새 사용자 등록 2단계(구버전 discord.py용): 동맹 선택 후 저장 (칭호를 누르다 온 경우 바로 임명까지)"""

    def __init__(self, nickname: str, title_no: int | None, lang: str = "ko"):
        super().__init__(timeout=300)
        self.nickname, self.title_no, self.lang, self.done = nickname, title_no, lang, False
        sel = discord.ui.Select(placeholder=tr(lang, "modal.alliance_ph"),
                                options=[discord.SelectOption(label=alliance_label(lang, a), value=a) for a in ALLIANCES])
        sel.callback = self.chosen
        self.add_item(sel)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if await reject_maintenance(interaction):
            return False
        if reason := deny_reason(interaction):
            await interaction.response.send_message(reason, ephemeral=True)
            return False
        return True

    async def chosen(self, interaction: discord.Interaction):
        lang = self.lang
        uid = str(interaction.user.id)
        if self.done:
            return await interaction.response.send_message(tr(lang, "alliance.already"), ephemeral=True)
        if owner := nick_owner(self.nickname, uid):  # 선택하는 사이 같은 닉네임이 등록된 경우
            return await interaction.response.send_message(
                tr(lang, "alliance.race", nick=esc(self.nickname)), ephemeral=True)
        self.done = True
        alliance = interaction.data["values"][0]
        set_user(uid, self.nickname, interaction.user, alliance)
        log("최초 등록", interaction.user, f"{self.nickname} / 동맹 {alliance}")
        if self.title_no is None:
            return await interaction.response.send_message(
                tr(lang, "reg.done", nick=esc(self.nickname), alliance=alliance_label(lang, alliance)), ephemeral=True)
        await start_appoint(interaction, self.title_no)


class TitlePanel(discord.ui.View):
    def __init__(self, held: int | None = None, register: bool = False, lang: str = "ko"):
        super().__init__(timeout=None)  # 재시작 후에도 버튼 유지
        for n in TITLE_NAMES:
            b = discord.ui.Button(label=tn(lang, n), style=discord.ButtonStyle.primary, custom_id=f"title:{n}", row=0)
            b.callback = self._title_cb(n)
            self.add_item(b)
        # 마지막 칸에 반납 버튼. /칭호로 열 때는 칭호를 가진 사람(내무장관 제외)에게만 보이고, 가진 칭호 이름이 표시됨
        # (재시작 후에도 열려 있는 패널의 버튼이 동작하도록, 등록용 뷰(register=True)에는 항상 포함)
        if register or (held and held != MINISTER_NO):
            label = tr(lang, "panel.return", title=tn(lang, held)) if held and held != MINISTER_NO else tr(lang, "panel.return_generic")
            rb = discord.ui.Button(label=label, style=discord.ButtonStyle.danger, custom_id="title:return", row=1)
            rb.callback = self._return
            self.add_item(rb)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if await reject_maintenance(interaction):
            return False
        # 길드를 나갔거나 역할이 빠진 사람은 예전 패널 버튼도 못 누르게
        if reason := deny_reason(interaction):
            await interaction.response.send_message(reason, ephemeral=True)
            return False
        return True

    @staticmethod
    def _title_cb(n: int):
        async def cb(interaction: discord.Interaction):
            lang = lang_of(interaction)
            if msg := busy_message(n, str(interaction.user.id), lang):
                return await interaction.response.send_message(msg, ephemeral=True)
            if str(interaction.user.id) not in users.get():  # 처음이거나 정보가 지워진 경우: 초대 코드로 등록 (관리자 본인만 직접 입력)
                modal = NicknameModal(title_no=n, lang=lang) if interaction.user.id == ADMIN_ID else InviteModal(n, lang)
                return await interaction.response.send_modal(modal)
            await start_appoint(interaction, n)
        return cb

    async def _return(self, interaction: discord.Interaction):
        await start_return(interaction)


class DeleteConfirmView(discord.ui.View):
    def __init__(self, lang: str = "ko"):
        super().__init__(timeout=120)
        self.lang = lang
        b = discord.ui.Button(label=tr(lang, "privacy.delete_confirm"), style=discord.ButtonStyle.danger)
        b.callback = self.confirm
        self.add_item(b)

    async def confirm(self, interaction: discord.Interaction):
        if await reject_maintenance(interaction):
            return
        uid = str(interaction.user.id)
        if uid not in users.get():
            return await interaction.response.edit_message(content=tr(self.lang, "privacy.none_short"), view=None)
        await interaction.response.edit_message(content=await request_delete(uid, interaction.user, self.lang), view=None)


class PinModal(discord.ui.Modal):
    """웹 로그인용 PIN(숫자 4자리) 설정·변경. 바꾸면 웹에 로그인돼 있던 기기는 모두 로그아웃됨"""

    def __init__(self, lang: str = "ko"):
        super().__init__(title=tr(lang, "pin.title"))
        self.lang = lang
        self.pin = discord.ui.TextInput(label=tr(lang, "pin.label"), min_length=4, max_length=4)
        self.add_item(self.pin)

    async def on_submit(self, interaction: discord.Interaction):
        if await reject_maintenance(interaction):
            return
        uid = str(interaction.user.id)
        entry = users.get().get(uid)
        if nick_of(entry) is None:
            return await interaction.response.send_message(tr(self.lang, "privacy.none_short"), ephemeral=True)
        if not valid_pin(self.pin.value.strip()):
            return await interaction.response.send_message(tr(self.lang, "web.err.pin_format"), ephemeral=True)
        if not isinstance(entry, dict):  # 예전 문자열 형식이면 새 형식으로
            set_user(uid, entry, interaction.user)
        users.get()[uid]["pin"] = hash_pin(self.pin.value.strip())
        users.save()
        log("웹 PIN 설정", interaction.user)
        await interaction.response.send_message(
            tr(self.lang, "pin.done", nick=esc(nick_of(entry))), ephemeral=True)


class RateLimit:
    """key(닉네임·IP)별로 window초 안에 limit번까지. 넘었으면 풀릴 때까지 남은 초를 알려줌"""

    def __init__(self, limit: int, window: int):
        self.limit, self.window, self.hits = limit, window, {}

    def left(self, key: str) -> int:
        now = time.time()
        q = [t for t in self.hits.get(key, []) if now - t < self.window]
        if q:
            self.hits[key] = q
        else:
            self.hits.pop(key, None)
        return math.ceil(q[0] + self.window - now) if len(q) >= self.limit else 0

    def hit(self, key: str):
        self.hits.setdefault(key, []).append(time.time())

    def clear(self, key: str):
        self.hits.pop(key, None)


# ---------- 정보 변경 승인 (디스코드·웹 공용) ----------
# 닉네임·동맹 변경은 users.json의 "pending"에 넣어 두고 관리자에게 DM으로 승인 요청. 승인 전까지는 기존 정보 사용
# (처음 등록은 승인 없이 바로, PIN 변경도 바로. 관리자 본인의 변경은 바로 반영)
def tag(nick: str, alliance: str | None) -> str:
    return f"[{alliance or '-'}]{nick}"


def apply_change(uid: str, nickname: str, alliance: str | None, by, note: str = ""):
    entry = users.get().get(uid)
    old, old_alliance = nick_of(entry), alliance_of(entry)
    set_user(uid, nickname, None, alliance)
    if old != nickname:
        log("닉네임 변경", by, f"{uid} / {old} → {nickname}{note}")
        rename_in_titles(uid, nickname)
    if old_alliance != alliance:
        log("동맹 변경", by, f"{uid} / {old_alliance or '미등록'} → {alliance}{note}")


async def send_request(uid: str, pending: dict, title: str, change_line: str, actor, lang: str) -> bool:
    """users.json의 pending에 요청을 넣고 관리자에게 승인/거절 DM. DM이 실패하면 요청을 취소하고 False"""
    entry = users.get()[uid]
    if not isinstance(entry, dict):  # 예전 문자열 형식이면 새 형식으로
        set_user(uid, nick_of(entry), None)
        entry = users.get()[uid]
    old_pending = entry.get("pending")
    rid = secrets.token_hex(4)
    entry["pending"] = {**pending, "id": rid, "at": f"{now_kst():%Y-%m-%d %H:%M:%S}"}
    users.save()
    view = discord.ui.View(timeout=None)
    view.add_item(ChangeButton("ok", uid, rid))
    view.add_item(ChangeButton("no", uid, rid))
    via = "웹" if uid.startswith("web:") else f"디스코드 <@{uid}>"
    text = (f"{title} ({via})\n"
            f"현재: {esc(tag(nick_of(entry), alliance_of(entry)))}\n"
            f"{change_line}\n"
            f"유저ID: `{uid}`")
    try:
        admin = await bot.fetch_user(ADMIN_ID)
        await admin.send(text, view=view)
    except discord.HTTPException as e:
        if old_pending:
            entry["pending"] = old_pending
        else:
            entry.pop("pending", None)
        users.save()
        log("변경 요청 실패", actor, f"관리자 DM 실패: {e!r}")
        return False
    return True


async def request_change(uid: str, nickname: str, alliance: str | None, actor, lang: str) -> str:
    """정보 변경 요청. 안내 문구를 돌려줌"""
    entry = users.get().get(uid)
    if uid == str(ADMIN_ID):
        apply_change(uid, nickname, alliance, actor)
        return tr(lang, "info.changed", nick=esc(nickname), alliance=alliance_label(lang, alliance) if alliance else tr(lang, "info.alliance_none"))
    cur = tag(nick_of(entry), alliance_of(entry))
    if not await send_request(uid, {"nickname": nickname, "alliance": alliance}, "📝 정보 변경 승인 요청",
                              f"변경: **{esc(tag(nickname, alliance))}**", actor, lang):
        return tr(lang, "change.dm_fail")
    log("변경 요청", actor, f"{cur} → {tag(nickname, alliance)}")
    return tr(lang, "change.requested", nick=esc(nickname), alliance=alliance or "-")


async def request_delete(uid: str, actor, lang: str) -> str:
    """정보 삭제 요청. 관리자가 승인하면 삭제 (삭제 후 재등록으로 승인을 피하지 못하게). 관리자 본인은 바로 삭제"""
    entry = users.get().get(uid)
    if uid == str(ADMIN_ID):
        users.get().pop(uid, None)
        users.save()
        log("닉네임 삭제", actor, f"{nick_of(entry)} (관리자 본인)")
        return tr(lang, "privacy.deleted")
    if not await send_request(uid, {"delete": True}, "🗑️ 정보 삭제 승인 요청", "삭제: 저장된 닉네임·동맹·PIN", actor, lang):
        return tr(lang, "change.dm_fail")
    log("삭제 요청", actor, tag(nick_of(entry), alliance_of(entry)))
    return tr(lang, "delete.requested")


async def tell_user(uid: str, key: str, **kw):
    """디스코드 유저에게 결과 DM (실패해도 무시). 웹 유저는 웹페이지에서 바뀐 정보로 확인"""
    if not uid.isdigit():
        return
    lang = langs.get().get(uid) or "ko"
    try:
        await (await bot.fetch_user(int(uid))).send(tr(lang, key, **kw))
    except discord.HTTPException:
        pass


class ChangeButton(discord.ui.DynamicItem[discord.ui.Button], template=r"chg:(?P<act>ok|no):(?P<uid>.+):(?P<rid>[0-9a-f]{8})"):
    """관리자 DM의 승인/거절 버튼 (봇을 다시 켜도 동작)"""

    def __init__(self, act: str, uid: str, rid: str):
        super().__init__(discord.ui.Button(
            label="승인" if act == "ok" else "거절",
            style=discord.ButtonStyle.success if act == "ok" else discord.ButtonStyle.danger,
            custom_id=f"chg:{act}:{uid}:{rid}"))
        self.act, self.uid, self.rid = act, uid, rid

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(match["act"], match["uid"], match["rid"])

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return interaction.user.id == ADMIN_ID

    async def callback(self, interaction: discord.Interaction):
        entry = users.get().get(self.uid)
        p = entry.get("pending") if isinstance(entry, dict) else None
        if not p or p.get("id") != self.rid:
            result = "이미 처리됐거나, 새 요청으로 바뀌었거나, 정보가 삭제된 요청이에요."
        else:
            entry.pop("pending")
            users.save()
            name, alliance = p.get("nickname"), p.get("alliance")
            if p.get("delete"):  # 정보 삭제 요청
                if self.act == "no":
                    log("삭제 거절", interaction.user, f"{self.uid} / {nick_of(entry)}")
                    result = "❌ 거절했어요. 정보는 그대로예요."
                    await tell_user(self.uid, "delete.rejected")
                else:
                    users.get().pop(self.uid, None)
                    users.save()
                    log("닉네임 삭제", interaction.user, f"{self.uid} / {nick_of(entry)} (승인)")
                    result = "✅ 승인해서 삭제했어요."
                    await tell_user(self.uid, "delete.approved")
            elif self.act == "no":
                log("변경 거절", interaction.user, f"{self.uid} / {tag(name, alliance)}")
                result = "❌ 거절했어요."
                await tell_user(self.uid, "change.rejected")
            elif name != nick_of(entry) and (owner := nick_owner(name, self.uid)):
                log("변경 거절", interaction.user, f"{self.uid} / {name} 은(는) 그 사이 {owner} 가 등록함")
                result = f"⚠️ 그 사이 다른 분({owner})이 **{esc(name)}** 을(를) 등록해서 반영하지 못했어요. 요청은 취소됐어요."
                await tell_user(self.uid, "change.rejected")
            else:
                apply_change(self.uid, name, alliance, interaction.user, " (승인)")
                result = "✅ 승인해서 반영했어요."
                await tell_user(self.uid, "change.approved", nick=esc(name), alliance=alliance or "-")
        await interaction.response.edit_message(content=f"{interaction.message.content}\n\n{result}", view=None)


# ---------- 웹으로 먼저 가입한 분의 디스코드 연결 ----------
LINK_FAIL = RateLimit(5, 15 * 60)  # 디스코드 유저별로 웹 PIN 5번 틀리면 15분 잠금


def link_web_account(web_uid: str, user) -> dict:
    """웹 계정(web:...)을 디스코드 유저ID로 옮김. 보유 칭호 기록도 같이 옮김"""
    uid = str(user.id)
    data = users.get()
    entry = data.pop(web_uid)
    entry.pop("web", None)
    entry["discord"] = discord_name(user)
    data[uid] = entry
    users.save()
    for h in titles.get().values():
        if isinstance(h, dict) and h.get("uid") == web_uid:
            h["uid"] = uid
    titles.save()
    log("웹 계정 연결", user, f"{web_uid} → {uid} / {nick_of(entry)}")
    return entry


class LinkPinModal(discord.ui.Modal):
    def __init__(self, web_uid: str, title_no: int | None, lang: str):
        super().__init__(title=tr(lang, "link.title"))
        self.web_uid, self.title_no, self.lang = web_uid, title_no, lang
        self.pin = discord.ui.TextInput(label=tr(lang, "pin.label"), min_length=4, max_length=4)
        self.add_item(self.pin)

    async def on_submit(self, interaction: discord.Interaction):
        if await reject_maintenance(interaction):
            return
        lang, key = self.lang, str(interaction.user.id)
        if sec := LINK_FAIL.left(key):
            return await interaction.response.send_message(
                tr(lang, "web.err.locked", m=max(1, math.ceil(sec / 60))), ephemeral=True)
        entry = users.get().get(self.web_uid)
        if str(interaction.user.id) in users.get() or not isinstance(entry, dict):
            return await interaction.response.send_message(tr(lang, "alliance.already"), ephemeral=True)
        if not await asyncio.to_thread(check_pin, entry, self.pin.value.strip()):
            LINK_FAIL.hit(key)
            log("웹 계정 연결 실패", interaction.user, f"{self.web_uid} / {nick_of(entry)}")
            return await interaction.response.send_message(tr(lang, "link.fail"), ephemeral=True)
        LINK_FAIL.clear(key)
        entry = link_web_account(self.web_uid, interaction.user)
        if self.title_no is None:
            return await interaction.response.send_message(
                tr(lang, "link.done", nick=esc(nick_of(entry)), alliance=alliance_of(entry) or "-"), ephemeral=True)
        await start_appoint(interaction, self.title_no)  # 칭호를 누르다 온 경우 바로 임명


class LinkView(discord.ui.View):
    def __init__(self, web_uid: str, title_no: int | None, lang: str):
        super().__init__(timeout=300)
        self.web_uid, self.title_no, self.lang = web_uid, title_no, lang
        b = discord.ui.Button(label=tr(lang, "link.button"), style=discord.ButtonStyle.primary)
        b.callback = self.open
        self.add_item(b)

    async def open(self, interaction: discord.Interaction):
        await interaction.response.send_modal(LinkPinModal(self.web_uid, self.title_no, self.lang))


class PrivacyView(discord.ui.View):
    def __init__(self, lang: str = "ko"):
        super().__init__(timeout=None)
        self.lang = lang
        cb = discord.ui.Button(label=tr(lang, "privacy.change"), style=discord.ButtonStyle.primary)
        cb.callback = self.change
        db = discord.ui.Button(label=tr(lang, "privacy.delete"), style=discord.ButtonStyle.danger)
        db.callback = self.delete
        self.add_item(cb)
        if WEB_ON:  # 웹페이지를 켰을 때만: 디스코드로 등록한 분이 웹에서도 로그인할 수 있게 PIN 설정
            pb = discord.ui.Button(label=tr(lang, "privacy.pin"), style=discord.ButtonStyle.secondary)
            pb.callback = self.pin
            self.add_item(pb)
        self.add_item(db)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if await reject_maintenance(interaction):
            return False
        if reason := deny_reason(interaction):
            await interaction.response.send_message(reason, ephemeral=True)
            return False
        return True

    async def change(self, interaction: discord.Interaction):
        entry = users.get().get(str(interaction.user.id))
        old = nick_of(entry)
        if old is None:
            return await interaction.response.send_message(tr(self.lang, "privacy.none_btn"), ephemeral=True)
        await interaction.response.send_modal(NicknameModal(old=old, old_alliance=alliance_of(entry), lang=self.lang))

    async def pin(self, interaction: discord.Interaction):
        if str(interaction.user.id) not in users.get():
            return await interaction.response.send_message(tr(self.lang, "privacy.none_short"), ephemeral=True)
        await interaction.response.send_modal(PinModal(self.lang))

    async def delete(self, interaction: discord.Interaction):
        if str(interaction.user.id) not in users.get():
            return await interaction.response.send_message(tr(self.lang, "privacy.none_short"), ephemeral=True)
        await interaction.response.send_message(tr(self.lang, "privacy.delete_prompt"),
                                                view=DeleteConfirmView(self.lang), ephemeral=True)


class LangView(discord.ui.View):
    """/languages: KOR / ENG 중 하나를 버튼으로 선택"""

    def __init__(self):
        super().__init__(timeout=300)
        for code, label in (("ko", "🇰🇷 KOR"), ("en", "🇬🇧 ENG"), ("zh", "🇹🇼 ZHT"), ("ja", "🇯🇵 JPN")):
            b = discord.ui.Button(label=label, style=discord.ButtonStyle.primary)
            b.callback = self._pick(code)
            self.add_item(b)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if await reject_maintenance(interaction):
            return False
        if reason := deny_reason(interaction):
            await interaction.response.send_message(reason, ephemeral=True)
            return False
        return True

    @staticmethod
    def _pick(code: str):
        async def cb(interaction: discord.Interaction):
            langs.get()[str(interaction.user.id)] = code
            langs.save()
            log("언어 설정", interaction.user, code)
            await interaction.response.edit_message(content=tr(code, "lang.set"), view=None)
        return cb


# ---------- 디스코드 ----------
# 길드원용 명령어 이름·설명은 영어가 기본이고, 디스코드 앱 언어에 맞춰 아래 번역으로 보임 (그 밖의 언어는 영어)
# 관리자용 명령어(화면·동결해제·내무장관)는 번역 없이 한국어로 고정
COMMAND_TEXT = {
    discord.Locale.korean: {
        "title": "칭호", "Open the title menu": "칭호 임명 메뉴 열기! 어떤 칭호로 할래? 🥁",
        "profile": "개인정보", "View, edit or delete my nickname and alliance info": "내 닉네임·동맹 정보 확인, 변경, 삭제할 수 있어!",
        "titles": "칭호현황", "See who currently holds which title": "지금 누가 어떤 칭호를 가지고 있는지 볼 수 있어!",
        "languages": "언어", "Choose your language (KOR / ENG / ZHT / JPN)": "사용할 언어를 골라 줘! (KOR / ENG / ZHT / JPN)",
    },
    discord.Locale.taiwan_chinese: {
        "title": "稱號", "Open the title menu": "開啟稱號任命選單！你想要哪個稱號呢？ 🥁",
        "profile": "個人資料", "View, edit or delete my nickname and alliance info": "查看、修改或刪除我的暱稱與同盟資料喔！",
        "titles": "稱號現況", "See who currently holds which title": "來看看現在誰持有哪些稱號吧！",
        "languages": "語言", "Choose your language (KOR / ENG / ZHT / JPN)": "選擇你要用的語言喔！ (KOR / ENG / ZHT / JPN)",
    },
    discord.Locale.japanese: {
        "title": "呼称", "Open the title menu": "呼称の任命メニューを開くよ！どれにする？ 🥁",
        "profile": "プロフィール", "View, edit or delete my nickname and alliance info": "自分のニックネームと同盟の情報を確認・変更・削除できるよ！",
        "titles": "呼称状況", "See who currently holds which title": "いまどの呼称を誰が持ってるか見てみよう！",
        "languages": "言語", "Choose your language (KOR / ENG / ZHT / JPN)": "使う言語を選んでね！ (KOR / ENG / ZHT / JPN)",
    },
}


class CommandTranslator(app_commands.Translator):
    async def translate(self, string, locale, context):
        return COMMAND_TEXT.get(locale, {}).get(string.message)


class GuildTree(app_commands.CommandTree):
    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if await reject_maintenance(interaction):
            return False
        if interaction.command:
            log("명령어", interaction.user, f"/{interaction.command.name}")
        return True


class Bot(discord.Client):
    def __init__(self):
        super().__init__(intents=discord.Intents.default())
        # 길드 설치 전용: 서버 채널에서만 명령어 노출 (DM·그룹DM·유저 설치 X)
        self.tree = GuildTree(
            self,
            allowed_installs=app_commands.AppInstallationType(guild=True, user=False),
            allowed_contexts=app_commands.AppCommandContext(guild=True, dm_channel=False, private_channel=False),
        )

    async def setup_hook(self):
        log("봇 시작")
        users.get()
        titles.get()
        self.add_view(TitlePanel(register=True))
        self.add_dynamic_items(ChangeButton)  # 관리자 DM의 승인/거절 버튼
        await self.tree.set_translator(CommandTranslator())
        if GUILD_ID:
            # 우리 길드에만 등록 (즉시 반영), 예전 전역 명령어는 정리
            guild = discord.Object(GUILD_ID)
            self.tree.copy_global_to(guild=guild)
            await self.tree.sync(guild=guild)
            self.tree.clear_commands(guild=None)
        await self.tree.sync()
        self.loop.create_task(maintenance_watch())
        try:  # 1단계: 게임 생사·메모리 기록만 함 (조작 없음, 실패해도 봇엔 영향 없음)
            watch.start(lambda: adbutils.adb.device(serial=SERIAL), GAME_PACKAGE, BASE,
                        lambda e, d="": log(e, detail=d), notify=notify_admin, loop=self.loop,
                        in_maintenance=in_maintenance)
        except Exception as e:
            log("감시 시작 실패", detail=repr(e))
        if WEB_ON:
            await start_web()
        if AUTO_SETUP:
            claim_device("시작 준비(게임 실행·초기 세팅)")  # 요청이 들어오기 전에 먼저 선점
            self.loop.create_task(auto_start())

    async def on_message(self, message: discord.Message):
        # 지정 채널은 관리자와 봇의 메시지만 남김 (봇에 '메시지 관리' 권한 필요)
        if message.channel.id not in CLEAN_CHANNEL_IDS or not message.guild:
            return
        if message.author.id in (ADMIN_ID, self.user.id):
            return
        try:
            await message.delete()
            log("메시지 삭제", message.author, f"채널 {message.channel.id}")
        except discord.Forbidden:
            log("메시지 삭제 실패", detail=f"권한 없음 (채널 {message.channel.id}, 메시지 관리 권한 필요)")
        except discord.HTTPException as e:
            log("메시지 삭제 실패", detail=repr(e))

    async def on_guild_join(self, guild: discord.Guild):
        # 다른 서버에 초대되면 바로 나감
        if GUILD_ID and guild.id != GUILD_ID:
            print(f"[info] left a server that is not allowed: {guild.id}")
            await guild.leave()


async def run_step(name: str, action, tries: int = 6) -> bool:
    """게임 실행/매크로 실행. 에뮬레이터가 아직 준비 안 됐을 수 있어 실패하면 30초 간격으로 재시도"""
    for n in range(1, tries + 1):
        try:
            await asyncio.to_thread(action)
            log("자동 시작", detail=f"{name} 완료")
            return True
        except Exception as e:
            log("자동 시작 오류", detail=f"{name} {n}/{tries}회 실패: {e!r}")
            if n < tries:
                await asyncio.sleep(30)
    return False


def _boot_to_idle():
    d = ensure_device()
    sc = get_screen(d)
    sc.ensure_idle(budget=420, booting=True)  # 방금 실행한 게임: 로딩·광고·타이틀을 최대 4분 기다리며 처리


def _wait_emulator_ready(max_sec: int = 240) -> float:
    """에뮬레이터가 부팅돼 화면이 나올 때까지 대기 (LD 바탕화면처럼 게임 전 화면도 OK). 걸린 초를 돌려줌.
    ADB 연결 + sys.boot_completed + 검은 화면이 아닌 프레임이 2번 연속이면 준비된 걸로 봄. 시간 초과해도 그냥 진행"""
    t0 = time.time()
    good = 0
    while time.time() - t0 < max_sec:
        try:
            d = ensure_device()
            if d.shell("getprop sys.boot_completed", timeout=5).strip() == "1":
                frame = get_screen(d).grab()
                good = good + 1 if float(frame.mean()) > 8 else 0
                if good >= 2:
                    return time.time() - t0
        except Exception:
            good = 0
        time.sleep(2)
    return time.time() - t0


async def auto_start():
    """부팅 직후 자동 세팅. 끝날 때까지 칭호 요청은 '다른 작업 진행 중'으로 거부됨"""
    ok = False
    try:
        if SCREEN_GUARD:
            log("자동 시작", detail=f"에뮬레이터가 준비되면 게임 실행 (최대 {max(LAUNCH_DELAY, 240)}초 대기)")
            took = await asyncio.to_thread(_wait_emulator_ready, max(LAUNCH_DELAY, 240))
            log("자동 시작", detail=f"에뮬레이터 준비 확인 ({took:.0f}초)")
        else:
            log("자동 시작", detail=f"{LAUNCH_DELAY}초 뒤 게임 실행")
            await asyncio.sleep(LAUNCH_DELAY)
        if await run_step("게임 실행", launch_game):
            if SCREEN_GUARD:
                log("자동 시작", detail="화면을 보면서 Idle 화면까지 진행 (광고·타이틀·세팅 자동 처리)")
                ok = await run_step("초기 세팅", lambda: _boot_to_idle(), tries=3)  # 고정 대기 없이 화면을 보며 진행
            else:
                log("자동 시작", detail=f"{SETUP_DELAY}초 뒤 초기 세팅")
                await asyncio.sleep(SETUP_DELAY)
                ok = await run_step("초기 세팅", lambda: run_macro(SETUP_MACRO))
    finally:
        release_device()
    if ok:
        log("자동 시작 완료", detail="칭호 요청 받기 시작")
        await notify_admin("✅ 자동 시작 완료: 게임 실행과 초기 세팅을 마쳤어요.")
    else:
        await notify_admin("⚠️ 자동 시작 실패: 게임 실행 또는 초기 세팅을 하지 못했어요. 에뮬레이터를 확인해 주세요.\n"
                           "(칭호 요청은 받고 있지만 게임 상태가 맞지 않을 수 있어요. `/화면`으로 확인해 보세요.)")


async def maintenance_watch():
    """점검 시작·종료를 로그에 남김. 데이터는 바뀔 때마다 바로 저장되므로 점검 시작 시점엔 미저장분 없음"""
    was = in_maintenance()
    while True:
        await asyncio.sleep(10)
        now = in_maintenance()
        if now == was:
            continue
        if now:
            users.get()
            titles.get()
            log("점검 시작", detail=f"닉네임 {len(users.data)}명·칭호 보유 {len(titles.data)}건 저장 상태 확인, 오늘 로그 마감")
        else:
            log("운영 시작", detail="새 로그 파일")
        was = now


bot = Bot()


def admin_only():
    async def pred(interaction: discord.Interaction) -> bool:
        return interaction.user.id == ADMIN_ID
    return app_commands.check(pred)


def member_only():
    async def pred(interaction: discord.Interaction) -> bool:
        if reason := deny_reason(interaction):
            raise app_commands.CheckFailure(reason)
        return True
    return app_commands.check(pred)


@bot.tree.error
async def on_error(interaction: discord.Interaction, error):
    lang = lang_of(interaction)
    if isinstance(error, app_commands.CheckFailure):
        msg = str(error) or tr(lang, "err.noperm")
    else:
        msg = tr(lang, "err.generic", error=error)
        log("명령어 오류", interaction.user, repr(error))
    if interaction.response.is_done():
        await interaction.followup.send(msg, ephemeral=True)
    else:
        await interaction.response.send_message(msg, ephemeral=True)


@bot.tree.command(name="title", description="Open the title menu")
@member_only()
async def title_menu(interaction: discord.Interaction):
    held = held_title(str(interaction.user.id))
    lang = lang_of(interaction)
    await interaction.response.send_message(tr(lang, "panel.text"), view=TitlePanel(held, lang=lang), ephemeral=True)


@bot.tree.command(name="profile", description="View, edit or delete my nickname and alliance info")
@member_only()
async def cmd_privacy(interaction: discord.Interaction):
    lang = lang_of(interaction)
    entry = users.get().get(str(interaction.user.id))
    if nick_of(entry) is None:
        return await interaction.response.send_message(tr(lang, "privacy.none"), ephemeral=True)
    a = alliance_of(entry)
    p = entry.get("pending") if isinstance(entry, dict) else None
    pending = ("\n" + (tr(lang, "web.pending_delete") if p.get("delete") else
                       tr(lang, "web.pending", nick=esc(p["nickname"]), alliance=p.get("alliance") or "-"))) if p else ""
    await interaction.response.send_message(
        tr(lang, "privacy.show", nick=esc(nick_of(entry)),
           alliance=alliance_label(lang, a) if a else tr(lang, "info.alliance_none")) + pending
        + "\n\n" + tr(lang, "legal.links", base=LEGAL_BASE),
        view=PrivacyView(lang), ephemeral=True)


@bot.tree.command(name="languages", description="Choose your language (KOR / ENG / ZHT / JPN)")
@member_only()
async def cmd_languages(interaction: discord.Interaction):
    await interaction.response.send_message(tr(lang_of(interaction), "lang.prompt"), view=LangView(), ephemeral=True)


# ----- 관리자 전용 (일반 길드원에게는 명령어 목록에 안 보임) -----
@bot.tree.command(name="화면", description="[야마다쨩] 에뮬레이터 화면 캡처")
@app_commands.default_permissions(administrator=True)
@admin_only()
async def cmd_screen(interaction: discord.Interaction):
    await interaction.response.defer(ephemeral=True)
    png = await asyncio.to_thread(screenshot_png)
    await interaction.followup.send(file=discord.File(io.BytesIO(png), "screen.png"), ephemeral=True)


HAS_CHECKBOX = hasattr(discord.ui, "CheckboxGroup")  # 창 안에 체크박스 목록 지원 (최신 discord.py)


def freeze_left(title_no: int) -> int:
    """남은 동결 시간(초), 없으면 0"""
    return max(0, math.ceil(((titles.get().get(str(title_no)) or {}).get("until", 0)) - time.time()))


class UnfreezeModal(discord.ui.Modal):
    """동결을 풀 칭호를 체크박스로 고름 (내무장관 제외)"""

    def __init__(self):
        super().__init__(title="동결 해제")
        opts = []
        for n, name in TITLE_NAMES.items():
            left = freeze_left(n)
            desc = f"동결 {left // 60}분 {left % 60}초 남음" if left else "동결 없음"
            opts.append((name, str(n), desc))
        if HAS_CHECKBOX:
            self.picker = discord.ui.CheckboxGroup(
                min_values=1, max_values=len(opts),
                options=[discord.CheckboxGroupOption(label=l, value=v, description=d) for l, v, d in opts])
        else:  # 체크박스가 없는 discord.py: 여러 개 고르는 선택 목록으로 대신
            self.picker = discord.ui.Select(
                min_values=1, max_values=len(opts),
                options=[discord.SelectOption(label=l, value=v, description=d) for l, v, d in opts])
        self.add_item(discord.ui.Label(text="동결을 풀 칭호", component=self.picker))

    async def on_submit(self, interaction: discord.Interaction):
        picked = set(self.picker.values)
        nums = [int(v) for v in picked]
        data = titles.get()
        cleared = []
        for n in nums:
            h = data.get(str(n))
            if isinstance(h, dict) and h.get("until", 0) > 0:
                h["until"] = 0
                cleared.append(TITLE_NAMES[n])
        titles.save()
        log("동결 해제", interaction.user, ", ".join(cleared) or "해제할 동결 없음")
        await interaction.response.send_message(
            "동결을 해제했어요: " + ", ".join(cleared) if cleared else "선택한 칭호에 해제할 동결이 없어요.", ephemeral=True)


@bot.tree.command(name="동결해제", description="[야마다쨩] 칭호별 동결 해제")
@app_commands.default_permissions(administrator=True)
@admin_only()
async def cmd_unfreeze(interaction: discord.Interaction):
    if not HAS_MODAL_SELECT:  # 구버전: 창 안에 목록을 못 넣으니 전체 해제
        for h in titles.get().values():
            if isinstance(h, dict):
                h["until"] = 0
        titles.save()
        log("동결 해제", interaction.user, "전체")
        return await interaction.response.send_message("모든 칭호 동결을 해제했어요", ephemeral=True)
    await interaction.response.send_modal(UnfreezeModal())


@bot.tree.command(name="titles", description="See who currently holds which title")
@member_only()
async def cmd_holders(interaction: discord.Interaction):
    lang = lang_of(interaction)
    data = titles.get()
    lines = []
    for n in NAME_ALL:
        h = data.get(str(n))
        who_ = f"<@{h['uid']}> / " if h and interaction.user.id == ADMIN_ID else ""  # 멘션은 관리자에게만
        lines.append(f"**{tn(lang, n)}**: " + (f"{who_}{esc(h['nickname'])} ({at_text(lang, h['at'])})" if h else tr(lang, "titles.none")))
    await interaction.response.send_message("\n".join(lines) + "\n\n" + tr(lang, "titles.footer"), ephemeral=True)


@bot.tree.command(name="내무장관", description="[야마다쨩] 내무장관 임명/해제 (닉네임 / * = 나 / X = 해제)")
@app_commands.rename(target="대상")
@app_commands.describe(target="임명할 인게임 닉네임, * 이면 야마다쨩 본인, X 이면 내무장관 해제")
@app_commands.default_permissions(administrator=True)
@admin_only()
async def cmd_minister(interaction: discord.Interaction, target: str):
    deferred = False

    async def progress(_text: str = ""):  # 오래 걸리는 단계 직전에 디스코드 응답을 미리 받아 둠
        nonlocal deferred
        await interaction.response.defer(ephemeral=True)
        deferred = True

    _ok, msg = await minister_flow(target, interaction.user, lang_of(interaction), progress)
    if deferred:
        await interaction.followup.send(msg, ephemeral=True)
    else:
        await interaction.response.send_message(msg, ephemeral=True)


async def minister_flow(target: str, actor, lang: str, progress) -> tuple[bool, str]:
    """내무장관 임명/해제 (디스코드 /내무장관 · 웹 관리자 버튼 공용). target: 닉네임 / * = 관리자 본인 / X = 해제
    (성공 여부, 안내 문구)를 돌려줌. progress: 키 입력 직전에 부르는 코루틴 (디스코드는 응답 예약용)"""
    target = target.strip()
    if not target:
        return False, "대상을 입력해 주세요. (닉네임 / * / X)"
    if KEYS.get(str(MINISTER_NO)) is None:
        return False, "아직 내무장관 키(6) 좌표가 설정되지 않았어요. bot.py의 KEYS에 \"6\" 좌표를 넣어 주세요."

    data = titles.get()
    key = str(MINISTER_NO)
    cur = data.get(key)  # 현재 내무장관 기록

    release = target.upper() == "X"
    if release:
        if not cur:
            return False, "기록상 내무장관이 없어요. (titles.json 기준)"
        nickname, dismiss, uid = cur.get("nickname", ""), [MINISTER_NO], ""
    else:
        if target == "*":
            nickname = nick_of(users.get().get(str(ADMIN_ID)))
            if not nickname:
                return False, "관리자 본인의 인게임 닉네임이 users.json에 없어요. 먼저 /title로 닉네임을 등록해 주세요."
        else:
            nickname = target
        if cur and norm(cur.get("nickname", "")) == norm(nickname):
            return False, f"**{esc(nickname)}** 님은 이미 내무장관이에요."
        uid = nick_owner(nickname, "") or ""  # 등록된 유저면 보유 칭호도 같이 확인
        dismiss = [MINISTER_NO] if cur else []  # 먼저 현재 내무장관 해제
        other = held_title(uid)  # 대상이 가진 다른 칭호가 있으면 먼저 해제
        if other and other != MINISTER_NO:
            dismiss.append(other)

    if not claim_device("내무장관"):
        return False, device_busy_msg(lang)
    try:
        await progress("")
        await asyncio.to_thread(do_appoint, 0 if release else MINISTER_NO, nickname, dismiss)
    except Exception as e:
        log("내무장관 오류", actor, f"{target} / {e!r}")
        forget_dismissed(e, actor)
        return False, f"❌ 오류가 발생했어요. /화면으로 상태를 확인해 주세요. ({e!r})"
    finally:
        release_device()

    for k in dismiss:  # 해제된 칭호 기록 정리
        data.pop(str(k), None)
    if release:
        titles.save()
        log("내무장관 해제", actor, nickname)
        return True, f"내무장관(**{esc(nickname)}**)을 해제했어요."
    data[key] = {"uid": uid, "nickname": nickname, "at": f"{now_kst():%Y-%m-%d %H:%M:%S}", "until": 0}
    titles.save()
    log("내무장관 임명", actor, nickname)
    return True, (f"**{esc(nickname)}** 님을 내무장관에 임명했어요."
                  + (f"\n(먼저 {', '.join(NAME_ALL[k] for k in dismiss)} 해제)" if dismiss else ""))


# ---------- 웹페이지 (2.0.0) ----------
# 디스코드 없이: 처음엔 동맹 코드 + 닉네임 + 동맹 + PIN으로 등록, 이후엔 닉네임 + PIN으로 로그인
# 웹으로 등록한 분은 users.json에 "web:..." 아이디로 저장. 디스코드로 등록한 분은 /개인정보에서 PIN을 정하면 웹에서도 같은 정보로 로그인
# 관리자 기능(화면·동결해제·내무장관)은 디스코드에만 있음
# ---------- 다중언어 공지 (ko/en/zh/ja 같은 내용을 한 번에) ----------
# /공지 로 4개 국어 본문을 한 창에서 입력 → 지정 채널(ANNOUNCE_CHANNEL_ID, 없으면 명령을 친 채널)에 한 개의 글로 게시하고
# notices.json 에도 저장 (웹 공지 페이지가 같은 파일을 읽어 같은 내용을 보여줌)
# notices.json 형식: {"items": [{"id": 1, "at": "2026-12-02 04:00:00", "text": {"ko": "...", "en": "...", "zh": "...", "ja": "..."}}]}  (최신이 맨 뒤)
ANN_LANGS = (("ko", "🇰🇷 한국어"), ("en", "🇺🇸 English"), ("zh", "🇹🇼 中文"), ("ja", "🇯🇵 日本語"))
ANN_MAX = 1000  # 디스코드 임베드 칸 하나가 1024자까지
LEGAL_BASE = "https://titlegrantingyouth.com"  # 이용약관 {base}/terms · 개인정보 처리방침 {base}/privacy
ANNOUNCE_CHANNEL_ID = int(os.environ.get("ANNOUNCE_CHANNEL_ID") or 0)
ann_store = JsonStore(BASE / "notices.json")


def ann_fill_langs(raw: dict) -> dict:
    """비어 있는 언어는 영어(없으면 한국어) 본문으로 채워 4개 국어를 항상 갖춤"""
    base = (raw.get("en") or raw.get("ko") or "").strip()
    return {c: (raw.get(c) or "").strip() or base for c, _ in ANN_LANGS}


def ann_build_embed(text: dict) -> discord.Embed:
    emb = discord.Embed(color=0xF19AB9)
    for c, label in ANN_LANGS:
        emb.add_field(name=label, value=text[c][:ANN_MAX], inline=False)
    return emb


class NoticeModal(discord.ui.Modal):
    def __init__(self):
        super().__init__(title="공지 작성 (한국어만 필수, 빈 언어는 영어로 채움)")
        self.f = {}
        for c, label in ANN_LANGS:
            t = discord.ui.TextInput(label=label, style=discord.TextStyle.paragraph, required=(c == "ko"),
                                     max_length=ANN_MAX)
            self.f[c] = t
            self.add_item(t)

    async def on_submit(self, interaction: discord.Interaction):
        text = ann_fill_langs({c: t.value for c, t in self.f.items()})
        channel = bot.get_channel(ANNOUNCE_CHANNEL_ID) if ANNOUNCE_CHANNEL_ID else interaction.channel
        if channel is None:
            return await interaction.response.send_message(
                "공지 채널을 찾지 못했어요. ANNOUNCE_CHANNEL_ID 를 확인해 주세요.", ephemeral=True)
        try:
            await channel.send(embed=ann_build_embed(text), allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException as e:
            log("공지 오류", interaction.user, repr(e))
            return await interaction.response.send_message(f"공지를 올리지 못했어요. ({e!r})", ephemeral=True)
        data = ann_store.get()
        items = data.setdefault("items", [])
        nid = (items[-1]["id"] + 1) if items else 1
        items.append({"id": nid, "at": f"{now_kst():%Y-%m-%d %H:%M:%S}", "text": text})
        ann_store.save()
        log("공지 게시", interaction.user, f"#{nid} / 채널 {getattr(channel, 'id', '?')}")
        await interaction.response.send_message(f"공지 #{nid} 를 4개 국어로 올리고 notices.json 에 저장했어요.", ephemeral=True)


@bot.tree.command(name="공지", description="[야마다쨩] 4개 국어(ko/en/zh/ja) 공지 올리기")
@app_commands.default_permissions(administrator=True)
@admin_only()
async def cmd_notice(interaction: discord.Interaction):
    await interaction.response.send_modal(NoticeModal())


# ---------- 웹 가입 초대 코드 (관리자가 만들어 줌) ----------
# WEB_INVITE=1 이면 웹 가입은 초대 코드로만: 관리자가 /초대 로 닉네임·동맹을 정해 일회용 코드를 만들고, 받은 사람은 코드 + PIN만 입력
# invites.json에는 코드 원문 대신 해시를 저장 (파일이 새도 코드를 알 수 없음)
invites = JsonStore(BASE / "invites.json")  # {"코드해시": {"nickname", "alliance", "exp", "at"}}
INVITE_CHARS = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # 헷갈리는 글자(0 O 1 I L) 제외
INVITE_DAYS = 7  # 기본 유효 기간


def invite_key(code: str) -> str:
    return hashlib.sha256(re.sub(r"[^A-Z0-9]", "", code.upper()).encode()).hexdigest()


def prune_invites():
    data = invites.get()
    old = [k for k, v in data.items() if v.get("exp", 0) < time.time()]
    for k in old:
        data.pop(k)
    if old:
        invites.save()


def find_invite(code: str):
    prune_invites()
    k = invite_key(code)
    return (k, invites.get()[k]) if k in invites.get() else (None, None)


def revoke_invites(nickname: str) -> int:
    data = invites.get()
    keys = [k for k, v in data.items() if norm(v.get("nickname", "")) == norm(nickname)]
    for k in keys:
        data.pop(k)
    if keys:
        invites.save()
    return len(keys)


def new_invite(nickname: str, alliance: str, days: int) -> str:
    prune_invites()
    revoke_invites(nickname)  # 같은 닉네임으로 다시 만들면 이전 코드는 취소
    data = invites.get()
    while True:
        raw = "".join(secrets.choice(INVITE_CHARS) for _ in range(8))
        if invite_key(raw) not in data:
            break
    data[invite_key(raw)] = {"nickname": nickname, "alliance": alliance, "exp": int(time.time() + days * 86400),
                             "at": f"{now_kst():%Y-%m-%d %H:%M:%S}"}
    invites.save()
    return f"{raw[:4]}-{raw[4:]}"


@bot.tree.command(name="초대", description="[야마다쨩] 웹 가입 초대 코드 만들기 (닉네임은 쉼표로 여러 명 가능)")
@app_commands.rename(nicknames="닉네임", alliance="동맹", days="유효일수")
@app_commands.describe(nicknames="인게임 닉네임 (여러 명이면 쉼표로 구분, 최대 20명)", alliance="소속 동맹",
                       days=f"코드 유효 기간(일), 기본 {INVITE_DAYS}일")
@app_commands.autocomplete(alliance=alliance_autocomplete)
@app_commands.default_permissions(administrator=True)
@admin_only()
async def cmd_invite(interaction: discord.Interaction, nicknames: str, alliance: str,
                     days: app_commands.Range[int, 1, 30] = INVITE_DAYS):
    alliance = clean_alliance(alliance)
    if not alliance:
        return await interaction.response.send_message("동맹 이름은 1~12자로, 대괄호·특수문자 없이 입력해 주세요.", ephemeral=True)
    names = []
    for n in nicknames.split(","):
        n = n.strip()
        if n and norm(n) not in {norm(x) for x in names}:
            names.append(n)
    if not names:
        return await interaction.response.send_message("닉네임을 입력해 주세요.", ephemeral=True)
    if len(names) > 20 or any(len(n) > 30 for n in names):
        return await interaction.response.send_message("한 번에 최대 20명, 닉네임은 30자까지예요.", ephemeral=True)
    lines, made = [], 0
    for n in names:
        owner = nick_owner(n, "")
        if owner and not owner.startswith("web:"):
            lines.append(f"⚠️ **{esc(n)}**: 이미 등록된 닉네임이에요 ({owner}). 코드를 만들지 않았어요.")
            continue
        # 웹으로 먼저 가입한 분이면 이 코드는 디스코드 연결용 (디코 첫 등록 때 쓰면 웹 계정과 합쳐지고 동맹도 코드대로 바뀜)
        lines.append(f"**{esc(n)}**: `{new_invite(n, alliance, days)}`" + (" (웹 가입자: 디코 연결용)" if owner else ""))
        made += 1
        log("초대 생성", interaction.user, f"{n} / 동맹 {alliance} / {days}일")
    head = f"[{alliance}] 초대 코드 {made}개 (일회용, 만료 <t:{int(time.time() + days * 86400)}:R>)"
    warn = "" if INVITE_ONLY else "\n⚠️ 지금은 웹이 초대 방식이 아니에요. run.bat에 `set WEB_INVITE=1`을 넣고 봇을 다시 켜야 코드로 가입돼요."
    await interaction.response.send_message(head + "\n" + "\n".join(lines) + warn, ephemeral=True)


@bot.tree.command(name="동맹변경", description="[야마다쨩] 이용자의 소속 동맹 바꾸기 (바로 반영)")
@app_commands.rename(nickname="닉네임", alliance="동맹")
@app_commands.describe(nickname="인게임 닉네임", alliance="새 소속 동맹")
@app_commands.autocomplete(alliance=alliance_autocomplete)
@app_commands.default_permissions(administrator=True)
@admin_only()
async def cmd_set_alliance(interaction: discord.Interaction, nickname: str, alliance: str):
    alliance = clean_alliance(alliance)
    if not alliance:
        return await interaction.response.send_message("동맹 이름은 1~12자로, 대괄호·특수문자 없이 입력해 주세요.", ephemeral=True)
    uid = nick_owner(nickname.strip(), "")
    if not uid:
        return await interaction.response.send_message("등록된 닉네임이 아니에요.", ephemeral=True)
    old = alliance_of(users.get().get(uid))
    if old == alliance:
        return await interaction.response.send_message("이미 그 동맹이에요.", ephemeral=True)
    entry = users.get()[uid]
    apply_change(uid, nick_of(entry), alliance, interaction.user, " (관리자 지정)")
    await interaction.response.send_message(
        f"**{esc(nick_of(users.get()[uid]))}** 님의 동맹을 {old or '미등록'} → **{alliance}** 로 바꿨어요.", ephemeral=True)


@bot.tree.command(name="핀변경", description="[야마다쨩] 이용자의 웹 PIN을 새로 정해 주기 (PIN을 잊었을 때)")
@app_commands.rename(nickname="닉네임", pin="새핀번호")
@app_commands.describe(nickname="인게임 닉네임", pin="새 PIN (숫자 4자리)")
@app_commands.default_permissions(administrator=True)
@admin_only()
async def cmd_set_pin(interaction: discord.Interaction, nickname: str, pin: str):
    pin = pin.strip()
    if not valid_pin(pin):
        return await interaction.response.send_message("PIN은 숫자 4자리로 입력해 주세요.", ephemeral=True)
    uid = nick_owner(nickname.strip(), "")
    if not uid:
        return await interaction.response.send_message("등록된 닉네임이 아니에요.", ephemeral=True)
    entry = users.get()[uid]
    if not isinstance(entry, dict):  # 예전 문자열 형식이면 새 형식으로
        set_user(uid, entry)
    users.get()[uid]["pin"] = hash_pin(pin)  # 서명에 PIN이 들어가서 이 사람의 기존 웹 로그인은 모두 풀림
    users.save()
    nick = nick_of(users.get()[uid])
    log("웹 PIN 변경(관리자 지정)", interaction.user, f"대상 {nick}")  # PIN 값은 기록하지 않음
    await interaction.response.send_message(
        f"**{esc(nick)}** 님의 웹 PIN을 **{pin}** 으로 바꿨어요. 그분의 기존 웹 로그인은 모두 풀렸어요.\n"
        "새 PIN을 본인에게 전달하고, 로그인한 뒤 웹의 '내 정보'에서 본인이 원하는 PIN으로 바꾸라고 안내해 주세요.\n"
        "(PIN을 여러 번 틀려 잠겨 있었다면 15분 뒤에 풀려요.)", ephemeral=True)


@bot.tree.command(name="초대목록", description="[야마다쨩] 아직 쓰지 않은 웹 가입 초대 코드 목록")
@app_commands.default_permissions(administrator=True)
@admin_only()
async def cmd_invite_list(interaction: discord.Interaction):
    prune_invites()
    rows = sorted(invites.get().values(), key=lambda v: v.get("exp", 0))
    if not rows:
        return await interaction.response.send_message("대기 중인 초대 코드가 없어요.", ephemeral=True)
    text = "\n".join(f"[{v['alliance']}] **{esc(v['nickname'])}** (만료 <t:{v['exp']}:R>)" for v in rows[:40])
    await interaction.response.send_message(text + "\n-# 코드는 보안상 저장하지 않아서 다시 볼 수 없어요. 분실하면 /초대로 다시 만들면 이전 코드는 취소돼요.",
                                            ephemeral=True)


@bot.tree.command(name="초대취소", description="[야마다쨩] 웹 가입 초대 코드 취소")
@app_commands.rename(nickname="닉네임")
@app_commands.default_permissions(administrator=True)
@admin_only()
async def cmd_invite_cancel(interaction: discord.Interaction, nickname: str):
    n = revoke_invites(nickname.strip())
    if n:
        log("초대 취소", interaction.user, nickname.strip())
    await interaction.response.send_message(f"**{esc(nickname.strip())}** 초대 코드를 취소했어요." if n else "해당 닉네임의 초대 코드가 없어요.",
                                            ephemeral=True)


class WebUser:
    """웹으로 들어온 사용자 (로그·관리자 알림에서 디스코드 유저 대신 씀)"""

    def __init__(self, uid: str, nickname: str):
        self.id, self.nickname = uid, nickname

    def __str__(self):
        return f"[웹] {self.nickname}"


FAIL_BY_NICK = RateLimit(5, 15 * 60)  # 같은 IP에서 같은 닉네임으로 PIN 5번 틀리면 15분 잠금 (남이 일부러 틀려서 본인을 잠그지 못하게 IP별)
FAIL_BY_IP = RateLimit(10, 15 * 60)   # 같은 IP에서 PIN·동맹 코드 10번 틀리면 15분 잠금
REG_BY_IP = RateLimit(3, 60 * 60)     # 같은 IP에서 새 등록은 1시간에 3명까지
REQ_BY_IP = RateLimit(120, 60)        # 같은 IP에서 1분에 120번까지 (도배 방지)
COOKIE = "tgy_session"


def web_secret() -> bytes:
    """로그인 쿠키 서명 키. web_secret.key를 지우면 모든 웹 로그인이 풀림"""
    f = BASE / "web_secret.key"
    try:
        return f.read_text("utf-8").strip().encode()
    except FileNotFoundError:
        key = secrets.token_hex(32)
        f.write_text(key, "utf-8")
        return key.encode()


def _sign(body: str, uid: str) -> str:
    entry = users.get().get(uid)
    pin = entry.get("pin", "") if isinstance(entry, dict) else ""  # PIN을 바꾸면 예전 쿠키는 무효
    return hmac.new(web_secret(), f"{body}|{pin}".encode(), "sha256").hexdigest()


def make_session(uid: str) -> str:
    body = f"{uid}|{int(time.time()) + WEB_SESSION_DAYS * 86400}"
    return base64.urlsafe_b64encode(f"{body}|{_sign(body, uid)}".encode()).decode()


def session_uid(request: web.Request) -> str | None:
    """로그인 쿠키가 유효하면 유저ID (정보를 지웠거나 PIN이 바뀌었으면 None)"""
    try:
        uid, exp, sig = base64.urlsafe_b64decode(request.cookies.get(COOKIE, "")).decode().rsplit("|", 2)
        if int(exp) < time.time() or not hmac.compare_digest(sig, _sign(f"{uid}|{exp}", uid)):
            return None
    except ValueError:
        return None
    entry = users.get().get(uid)
    ok = isinstance(entry, dict) and entry.get("pin") and alliance_of(entry)
    return uid if ok else None  # 디스코드에서 동맹을 '기타'로 바꾸면 웹 로그인도 풀림


def set_session(request: web.Request, resp: web.Response, uid: str):
    secure = request.secure or request.headers.get("X-Forwarded-Proto") == "https"
    resp.set_cookie(COOKIE, make_session(uid), max_age=WEB_SESSION_DAYS * 86400, path="/",
                    httponly=True, samesite="Strict", secure=secure)


def client_ip(request: web.Request) -> str:
    ip = request.remote or "-"
    if ip in ("127.0.0.1", "::1"):  # 터널(같은 PC)을 거쳐 온 요청이면 터널이 알려준 실제 IP
        ip = (request.headers.get("CF-Connecting-IP")
              or request.headers.get("X-Forwarded-For", "").split(",")[0].strip() or ip)
    return ip


def web_lang(request: web.Request) -> str:
    lang = request.headers.get("X-Lang", "")
    return lang if lang in LANG_TEXT else "en"


def jres(ok: bool, msg: str = "", status: int = 200, **kw) -> web.Response:
    return web.json_response({"ok": ok, "msg": msg, **kw}, status=status)


def locked_msg(lang: str, sec: int) -> web.Response:
    return jres(False, tr(lang, "web.err.locked", m=max(1, math.ceil(sec / 60))), 429)


async def body_of(request: web.Request) -> dict:
    try:
        data = await request.json()
    except (ValueError, UnicodeDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def field(data: dict, key: str, limit: int = 30) -> str:
    v = data.get(key)
    return v.strip()[:limit] if isinstance(v, str) else ""


@web.middleware
async def web_guard(request: web.Request, handler):
    lang = web_lang(request)
    ip = client_ip(request)
    if REQ_BY_IP.left(ip):
        return jres(False, tr(lang, "web.err.rate"), 429)
    REQ_BY_IP.hit(ip)
    if request.method == "POST":
        # 다른 사이트에서 몰래 보내는 요청 차단 (이 헤더는 우리 페이지 스크립트만 붙일 수 있음)
        if request.headers.get("X-Requested-With") != "tgy":
            return jres(False, "forbidden", 403)
        if in_maintenance():
            return jres(False, tr(lang, "maint"), 503)
    try:
        resp = await handler(request)
    except web.HTTPException:
        raise
    except Exception as e:
        log("웹 오류", detail=f"{request.method} {request.path} / {e!r}")
        return jres(False, tr(lang, "web.err.server"), 500)
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("Referrer-Policy", "no-referrer")
    resp.headers.setdefault("X-Frame-Options", "DENY")
    resp.headers.setdefault("Cache-Control", "no-store")
    return resp


WEB_TEXT_PREFIXES = ("web.", "title.", "alliance.", "titles.", "panel.return", "maint", "info.alliance_none")


async def web_index(request: web.Request) -> web.Response:
    """web.html을 매번 읽어서 보냄 (봇을 끄지 않고 화면을 고쳐도 바로 반영)"""
    html = (BASE / "web.html").read_text("utf-8")
    nonce = secrets.token_urlsafe(16)
    texts = {lang: {k: v for k, v in t.items() if k.startswith(WEB_TEXT_PREFIXES)} for lang, t in LANG_TEXT.items()}
    boot = json.dumps({"text": texts, "invite": INVITE_ONLY, "titles": list(TITLE_NAMES), "minister": MINISTER_NO,
                       "terms": WEB_TERMS_URL, "privacy": WEB_PRIVACY_URL}, ensure_ascii=False).replace("</", "<\\/")
    html = html.replace("{{NONCE}}", nonce).replace("{{BOOT}}", boot)
    csp = (f"default-src 'none'; script-src 'nonce-{nonce}'; style-src 'nonce-{nonce}'; connect-src 'self'; "
           "img-src 'self' data:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
    return web.Response(text=html, content_type="text/html", headers={"Content-Security-Policy": csp})


LEGAL_TITLE = {"terms": {"ko": "이용약관", "en": "Terms of Service"},
               "privacy": {"ko": "개인정보 처리방침", "en": "Privacy Policy"},
               "notice": {"ko": "공지사항", "en": "Notices", "zh": "公告", "ja": "お知らせ"}}
LEGAL_LANGS = (("ko", "한국어"), ("en", "English"))  # 약관은 한국어·영어만 제공 (다른 언어는 영어로)
NOTICE_LANGS = (("ko", "한국어"), ("en", "English"), ("zh", "繁體中文"), ("ja", "日本語"))  # 공지는 4개 언어 (내용은 notices.json의 text.ko|en|zh|ja)


def browser_lang(header: str, allowed) -> str:
    """Accept-Language에서 지원하는 첫 언어 (ko·ja·zh·en). 없으면 영어"""
    for part in header.lower().split(","):
        tag = part.split(";")[0].strip()
        c = "ko" if tag.startswith("ko") else "ja" if tag.startswith("ja") else "zh" if tag.startswith("zh") else "en" if tag.startswith("en") else ""
        if c in allowed:
            return c
    return "en"


NOTICE_PAGE_MAX = 50  # 공지 페이지에 보여줄 최대 개수 (최신순)


def notice_item_html(body: str) -> str:
    """공지 본문 한 건 -> HTML. 줄이 '# '로 시작하면 공지 제목(h2, 페이지 제목 '공지사항'이 h1), '## '면 굵은 소제목, 나머지는 평문(줄바꿈·빈 줄 그대로). HTML 태그는 모두 글자로 처리"""
    parts, buf = [], []

    def flush():
        if any(x.strip() for x in buf):
            parts.append(f'<p class="note">{html_escape(chr(10).join(buf).rstrip())}</p>')
        buf.clear()
    for line in body.split("\n"):
        if line.startswith("## "):
            flush()
            parts.append(f'<p class="sub"><strong>{html_escape(line[3:].strip())}</strong></p>')
        elif line.startswith("# "):
            flush()
            parts.append(f"<h2>{html_escape(line[2:].strip())}</h2>")
        else:
            buf.append(line)
    flush()
    return "\n".join(parts)


def notice_body(lang: str) -> str:
    """공지 페이지 본문: notices.json(디코 /공지가 쌓는 파일)의 항목을 최신순으로. 그 언어 본문이 비면 영어 → 한국어 순으로 대신"""
    out = [f"<h1>{html_escape(LEGAL_TITLE['notice'][lang])}</h1>"]
    items = [x for x in (ann_store.get().get("items") or []) if isinstance(x, dict)]
    items.sort(key=lambda x: str(x.get("at") or ""))  # 날짜 오름차순 정렬 뒤 역순 = 최신순 (같으면 나중에 쓴 것이 위)
    for it in reversed(items[-NOTICE_PAGE_MAX:]):
        if not isinstance(it, dict):
            continue
        text = it.get("text")
        text = text if isinstance(text, dict) else {"ko": str(text or "")}
        body = (text.get(lang) or text.get("en") or text.get("ko") or "").strip()
        if body:
            out.append(f'<section class="nt">{notice_item_html(body)}</section>')  # 항목 하나당 박스 하나
    if len(out) == 1:
        out.append(f'<p class="empty">{html_escape(tr(lang, "web.notice_none"))}</p>')
    return "\n".join(out)


async def web_legal(request: web.Request) -> web.Response:
    """/terms, /privacy: legal 폴더의 문서(make_legal.py가 docs의 .docx에서 만듦), /notice: notices.json의 공지를 보여줌.
    ?lang=ko|en (공지는 ko|en|zh|ja), 없으면 브라우저 언어"""
    kind = request.match_info["kind"]
    lang = request.query.get("lang", "")
    if lang not in LEGAL_TITLE[kind]:
        lang = browser_lang(request.headers.get("Accept-Language", ""), LEGAL_TITLE[kind])
    body = notice_body(lang) if kind == "notice" else None
    for code in (lang, "en"):  # 약관·처리방침: 그 언어 문서가 없으면 영어 문서로
        if body is not None:
            break
        try:
            body = (BASE / "legal" / f"{kind}_{code}.html").read_text("utf-8")
        except OSError:
            continue
    if body is None:
        body = "<p>Coming soon.</p>"
    links = " ".join(f'<a href="/{kind}?lang={c}"{" class=on" if c == lang else ""}>{n}</a>'
                     for c, n in (NOTICE_LANGS if kind == "notice" else LEGAL_LANGS))
    other = {"terms": "privacy", "privacy": "terms"}.get(kind)  # 공지사항은 서로 이동할 문서 없음
    return doc_page(lang, LEGAL_TITLE[kind][lang], f'<nav><a href="/">←</a>{links}</nav>', body,
                    f'<a href="/{other}?lang={lang}">{LEGAL_TITLE[other][lang]}</a>' if other else "", plain=kind == "notice")


def doc_page(lang: str, title: str, nav: str, body: str, foot: str, plain: bool = False) -> web.Response:
    """약관·공지 같은 읽기 전용 전체 화면 페이지"""
    nonce = secrets.token_urlsafe(16)
    page = f"""<!doctype html><html lang="{lang}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex, nofollow"><title>{title}</title>
<style nonce="{nonce}">
:root{{--bg:#1d141a;--card:#2a1c25;--text:#f7e9ef;--muted:#bda3b0;--line:#4d3243;--accent:#f19ab9}}
html{{background:var(--bg);color-scheme:dark}}
*{{box-sizing:border-box}}body{{margin:0;background:var(--bg);color:var(--text);font:16px/1.7 system-ui,-apple-system,"Segoe UI","Noto Sans KR","Noto Sans TC","Noto Sans JP",sans-serif}}
main{{max-width:720px;margin:0 auto;padding:16px}}nav{{display:flex;gap:8px;flex-wrap:wrap;margin:8px 0 16px;font-size:14px}}
nav a{{color:var(--muted);text-decoration:none;border:1px solid var(--line);border-radius:6px;padding:4px 10px}}nav a.on{{border-color:var(--accent);color:var(--accent);font-weight:600}}
article{{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:8px 20px 20px}}
h1{{font-size:22px;margin:16px 0 4px}}h2{{font-size:17px;margin:24px 0 4px}}p{{margin:6px 0}}.date{{color:var(--muted);font-size:14px}}
ul{{margin:6px 0;padding-left:22px}}li{{margin:4px 0}}footer{{margin:16px 0 32px;text-align:center;font-size:14px}}footer a{{color:var(--muted);margin:0 8px}}
article.plain{{background:none;border:0;padding:0}}article a{{color:var(--accent)}}.note{{white-space:pre-wrap;word-break:break-word;margin:6px 0 0}}.sub{{margin:16px 0 0}}.nt{{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:0 20px 20px;margin:0 0 16px}}.nt h2{{margin-top:16px}}.empty{{color:var(--muted);padding:16px 0}}
</style></head><body><main>{nav}<article{' class=plain' if plain else ''}>{body}</article>
<footer>{foot}</footer></main></body></html>"""
    csp = f"default-src 'none'; style-src 'nonce-{nonce}'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
    return web.Response(text=page, content_type="text/html", headers={"Content-Security-Policy": csp})


async def web_state(request: web.Request) -> web.Response:
    """화면 갱신용: 내 정보, 칭호별 동결 남은 시간 (보유자 닉네임은 로그인한 분에게만)"""
    uid = session_uid(request)
    entry = users.get().get(uid) if uid else None
    data = titles.get()
    now = time.time()
    held = held_title(uid) if uid else None
    tl = []
    for n in NAME_ALL:
        h = data.get(str(n)) or {}
        mine = bool(uid) and h.get("uid") == uid
        tl.append({"no": n, "mine": mine, "left": 0 if mine else max(0, math.ceil(h.get("until", 0) - now)),
                   "holder": h.get("nickname") if uid else None,
                   "at": at_text(web_lang(request), h["at"]) if uid and h.get("at") else None})
    p = entry.get("pending") if isinstance(entry, dict) else None
    pend = ({"delete": True} if p.get("delete") else {"nickname": p["nickname"], "alliance": p.get("alliance")}) if p else None
    me = {"nickname": nick_of(entry), "alliance": alliance_of(entry), "held": held, "pending": pend,
          "admin": uid == str(ADMIN_ID)} if entry else None
    return jres(True, maint=in_maintenance(), busy=bool(device_job), me=me, titles=tl)


async def web_register(request: web.Request) -> web.Response:
    lang = web_lang(request)
    ip = client_ip(request)
    if sec := FAIL_BY_IP.left(ip) or REG_BY_IP.left(ip):
        return locked_msg(lang, sec)
    data = await body_of(request)
    pin = field(data, "pin")
    if not valid_pin(pin):
        return jres(False, tr(lang, "web.err.pin_format"))
    if data.get("agree") is not True:
        return jres(False, tr(lang, "web.err.agree"))
    raw = field(data, "code", 100)
    invite_key_ = None
    if INVITE_ONLY:  # 초대 코드: 닉네임·동맹이 코드에 정해져 있음
        invite_key_, inv = find_invite(raw)
        nick, alliance = (inv["nickname"], inv["alliance"]) if inv else ("", "")
    else:  # 동맹별 코드: 동맹은 코드가 정하고 닉네임은 직접 입력 (전부 비교해서 시간차로 알아내지 못하게)
        nick, alliance = field(data, "nickname"), ""
        for a, c in ALLIANCE_CODES.items():
            if hmac.compare_digest(raw.casefold().encode(), c.casefold().encode()):
                alliance = a
        if alliance and not nick:
            return jres(False, tr(lang, "web.err.nick"))
    if not alliance:
        FAIL_BY_IP.hit(ip)
        log("웹 로그인 실패", detail=f"{'초대' if INVITE_ONLY else '동맹'} 코드 오류 또는 만료 / IP {ip}")
        return jres(False, tr(lang, "web.err.invite" if INVITE_ONLY else "web.err.code"))
    if owner := nick_owner(nick, ""):
        e = users.get().get(owner)
        log("닉네임 중복 거부", WebUser("-", nick), f"웹 등록 (기존 사용자 {owner}) / IP {ip}")
        return jres(False, tr(lang, "web.err.taken" if isinstance(e, dict) and e.get("pin") else "web.err.discord_user"))
    uid = f"web:{secrets.token_hex(6)}"
    pin_hash = await asyncio.to_thread(hash_pin, pin)
    if nick_owner(nick, "") or (invite_key_ and invite_key_ not in invites.get()):  # 해시 계산하는 사이 같은 닉네임이 등록됐거나 코드가 쓰인 경우
        return jres(False, tr(lang, "web.err.taken"))
    users.get()[uid] = {"nickname": nick, "alliance": alliance, "pin": pin_hash, "web": True}
    users.save()
    if invite_key_:  # 일회용: 쓰는 즉시 폐기
        invites.get().pop(invite_key_, None)
        invites.save()
    REG_BY_IP.hit(ip)
    log("웹 등록", WebUser(uid, nick), f"동맹 {alliance} / IP {ip}")
    resp = jres(True, tr(lang, "web.registered", nick=nick, alliance=alliance_label(lang, alliance)))
    set_session(request, resp, uid)
    return resp


async def web_login(request: web.Request) -> web.Response:
    lang = web_lang(request)
    ip = client_ip(request)
    data = await body_of(request)
    nick, pin = field(data, "nickname"), field(data, "pin")
    key = f"{ip}|{norm(nick)}"
    if sec := FAIL_BY_IP.left(ip) or FAIL_BY_NICK.left(key):
        return locked_msg(lang, sec)
    owner = nick_owner(nick, "") if nick else None
    entry = users.get().get(owner) if owner else None
    if entry is not None and not (isinstance(entry, dict) and entry.get("pin")):
        return jres(False, tr(lang, "web.err.discord_user"))  # 디스코드로만 등록한 분
    if entry is None or not valid_pin(pin) or not await asyncio.to_thread(check_pin, entry, pin):
        FAIL_BY_IP.hit(ip)
        FAIL_BY_NICK.hit(key)
        log("웹 로그인 실패", detail=f"닉네임 {nick} / IP {ip}")
        if FAIL_BY_NICK.left(key):
            log("웹 차단", detail=f"닉네임 {nick} 15분 잠금 (이 IP에서만) / IP {ip}")
        return jres(False, tr(lang, "web.err.login"))
    FAIL_BY_NICK.clear(key)
    if not alliance_of(entry):  # 동맹이 등록돼 있지 않은 분
        return jres(False, tr(lang, "web.err.alliance"))
    log("웹 로그인", WebUser(owner, nick_of(entry)), f"IP {ip}")
    resp = jres(True)
    set_session(request, resp, owner)
    return resp


async def web_logout(request: web.Request) -> web.Response:
    resp = jres(True)
    resp.del_cookie(COOKIE, path="/")
    return resp


def web_user(request: web.Request) -> WebUser | None:
    uid = session_uid(request)
    return WebUser(uid, nick_of(users.get().get(uid))) if uid else None


async def _noop(_text: str):
    pass


async def web_appoint(request: web.Request) -> web.Response:
    lang = web_lang(request)
    if not (u := web_user(request)):
        return jres(False, tr(lang, "web.err.session"), 401)
    n = (await body_of(request)).get("title")
    if type(n) is not int or n not in TITLE_NAMES:
        return jres(False, "bad title", 400)
    # 브라우저를 닫아도 키 입력·기록 저장은 끝까지 진행되도록 shield
    msg = await asyncio.shield(asyncio.ensure_future(appoint_flow(u.id, n, lang, u, _noop)))
    return jres(True, msg)


async def web_return(request: web.Request) -> web.Response:
    lang = web_lang(request)
    if not (u := web_user(request)):
        return jres(False, tr(lang, "web.err.session"), 401)
    msg = await asyncio.shield(asyncio.ensure_future(return_flow(u.id, lang, u, _noop)))
    return jres(True, msg)


async def web_minister(request: web.Request) -> web.Response:
    """관리자 전용: 내무장관 박스 버튼. action=set → 관리자 본인을 임명(현재 내무장관이 있으면 먼저 해제), release → 해제"""
    lang = web_lang(request)
    if not (u := web_user(request)):
        return jres(False, tr(lang, "web.err.session"), 401)
    if u.id != str(ADMIN_ID):
        return jres(False, "forbidden", 403)
    action = (await body_of(request)).get("action")
    if action not in ("set", "release"):
        return jres(False, "bad action", 400)
    ok, msg = await asyncio.shield(asyncio.ensure_future(
        minister_flow("X" if action == "release" else "*", u, lang, _noop)))
    return jres(True, ("✅ " if ok else "") + msg)


async def web_profile(request: web.Request) -> web.Response:
    """닉네임·동맹 변경, PIN 변경(입력했을 때만)"""
    lang = web_lang(request)
    if not (u := web_user(request)):
        return jres(False, tr(lang, "web.err.session"), 401)
    data = await body_of(request)
    entry = users.get()[u.id]
    old, old_alliance = nick_of(entry), alliance_of(entry)
    name = field(data, "nickname") or old
    alliance = old_alliance  # 동맹 변경도 관리자 승인 후 반영
    if "alliance" in data and field(data, "alliance") != old_alliance:
        alliance = clean_alliance(data.get("alliance"))
        if not alliance:
            return jres(False, tr(lang, "alliance.required_register"))
    pin = field(data, "pin")
    if pin and not valid_pin(pin):
        return jres(False, tr(lang, "web.err.pin_format"))
    if name != old and nick_owner(name, u.id):
        log("닉네임 중복 거부", u, f"{name} (웹 정보 변경)")
        return jres(False, tr(lang, "nick.dup", nick=esc(name)))
    if name == old and alliance == old_alliance and not pin:
        return jres(False, tr(lang, "info.nochange"))
    msgs = []
    if pin:  # PIN은 승인 없이 바로
        users.get()[u.id]["pin"] = await asyncio.to_thread(hash_pin, pin)
        users.save()
        log("웹 PIN 설정", u, "웹에서 변경")
        msgs.append(tr(lang, "pin.done", nick=esc(old)))
    if name != old or alliance != old_alliance:  # 닉네임·동맹은 관리자 승인 후 반영
        msgs.append(await request_change(u.id, name, alliance, u, lang))
    resp = jres(True, "\n\n".join(msgs))
    if pin:
        set_session(request, resp, u.id)  # 새 PIN 기준으로 다시 로그인 (다른 기기는 로그아웃)
    return resp


async def web_delete(request: web.Request) -> web.Response:
    lang = web_lang(request)
    if not (u := web_user(request)):
        return jres(False, tr(lang, "web.err.session"), 401)
    msg = await request_delete(u.id, u, lang)  # 관리자 승인 후 삭제 (관리자 본인은 바로)
    resp = jres(True, msg)
    if u.id not in users.get():
        resp.del_cookie(COOKIE, path="/")
    return resp


async def start_web():
    app = web.Application(middlewares=[web_guard], client_max_size=16 * 1024)
    app.add_routes([
        web.get("/", web_index),
        web.get("/{kind:terms|privacy|notice}", web_legal),
        web.get("/api/state", web_state),
        web.post("/api/register", web_register),
        web.post("/api/login", web_login),
        web.post("/api/logout", web_logout),
        web.post("/api/appoint", web_appoint),
        web.post("/api/return", web_return),
        web.post("/api/minister", web_minister),
        web.post("/api/profile", web_profile),
        web.post("/api/delete", web_delete),
    ])
    runner = web.AppRunner(app, access_log=None)  # 접속 기록(IP)은 콘솔에 남기지 않음
    await runner.setup()
    try:
        await web.TCPSite(runner, WEB_HOST, WEB_PORT).start()
    except OSError as e:
        log("웹 시작 오류", detail=f"{WEB_HOST}:{WEB_PORT} 를 열 수 없어요 (다른 프로그램이 쓰는 중?): {e!r}")
        return
    log("웹 시작", detail=f"http://{WEB_HOST}:{WEB_PORT}")


bot.run(TOKEN)
