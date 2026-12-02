"""화면을 보고 움직이는 층: Idle 복구, 단계 확인, 자슬론(카나리) 검사.
bot.py와는 콜백으로만 연결됨 (순환 import 없음). 화면 판별 자체는 vision.py."""
import os
import time
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np

import vision

CANARY_NICK = os.environ.get("CANARY_NICK") or "자슬론"  # 항상 검색되는 계정 (자기 자신은 검색 안 되므로 봇 계정은 안 됨)

# 960x540 화면 기준 고정 좌표
BACK = (37, 32)               # 좌상단 뒤로가기 / 팝업 바깥 닫기 (기존 KEYS의 BS와 같은 자리)
RECONNECT_DEFAULT = (480, 353)
TITLE_TOUCH = (480, 300)      # 타이틀: 아무 곳이나 터치
PERM_TAB_TITLE = (66, 277)    # 커맨더 권한 화면의 '커맨더 칭호' 탭
AD_X_DEFAULT = (890, 133)
# 초기 세팅 경로(SETUP_MACRO와 같은 자리): 홈 → 월드 → 북마크 → 우호적 탭 → 바로가기 → 건물 → 정보 → 커맨더 집무실 → 칭호 탭
HOME_TO_WORLD = (43, 487)     # 홈 좌하단 '필드' 버튼 (월드로)
BOOKMARK_STAR = (357, 24)     # 월드 지도 상단 ★ (북마크)
BM_FRIENDLY_TAB = (133, 246)  # 북마크 '우호적' 탭
MAP_CENTER = (480, 270)       # 세인트 베일 건물
OCC_OFFICE_BTN = (668, 473)   # 점령 정보의 '커맨더 집무실' 버튼


class ScreenError(Exception):
    """화면이 기대와 달라 진행할 수 없음 (임명 오류로 처리됨)"""


class PlayerNotFound(ScreenError):
    """요청한 닉네임은 검색되지 않는데 자슬론은 검색됨 → 그 플레이어는 외부 이벤트 중(또는 닉네임이 다름)"""


class SearchBroken(ScreenError):
    """자슬론도 검색되지 않음 → 검색 기능 자체가 지연/오류"""


class Screen:
    def __init__(self, package, launch, run_setup, type_text, tap, log, base):
        self.package = package
        self.launch = launch          # 게임 실행
        self.run_setup = run_setup    # SETUP_MACRO 실행 (홈 → Idle)
        self.type_text = type_text    # 입력칸 비우고 입력
        self.tap = tap                # tap(x, y) 픽셀 좌표 탭
        self.log = log                # log(event, detail)
        self.udir = Path(base) / "logs" / "unknown"
        self.d = None                 # 호출 직전에 bot.py가 지정
        self.fix_ime = None           # 입력 실패 시 키보드 상태 점검·복구 (선택)

    # ---------- 기본 도구 ----------
    def grab(self):
        img = self.d.screenshot().convert("RGB")
        return np.asarray(img)[:, :, ::-1].copy()

    def alive(self) -> bool:
        return bool(self.d.shell(f"pidof {self.package}", timeout=8).strip())

    def save_unknown(self, frame, why: str):
        try:
            self.udir.mkdir(parents=True, exist_ok=True)
            files = sorted(self.udir.glob("*.png"))
            for f in files[:-59]:
                f.unlink()
            fn = self.udir / f"{datetime.now():%y%m%d_%H%M%S}.png"
            cv2.imwrite(str(fn), frame)
            self.log("알 수 없는 화면", f"{why} → logs/unknown/{fn.name}")
        except Exception as e:
            self.log("알 수 없는 화면", f"{why} (저장 실패 {e!r})")

    def settle(self, prev_frame, timeout=4.0):
        """탭한 뒤 화면이 바뀔 때까지 기다림 (바뀌고 나서 0.5초 더: 전환 효과 대기). 안 바뀌면 timeout 후 돌아감"""
        small = lambda f: cv2.resize(vision.to_gray(f), (96, 54), interpolation=cv2.INTER_AREA).astype("int16")
        base = small(prev_frame)
        end = time.time() + timeout
        while time.time() < end:
            time.sleep(0.3)
            if float(abs(small(self.grab()) - base).mean()) > 3:
                time.sleep(0.5)
                return True
        return False

    def expect(self, states, timeout=5.0, interval=0.35):
        """states 중 하나가 보일 때까지 폴링. 찾으면 (상태, 전체 판별결과), 시간 초과면 None"""
        want = set(states)
        end = time.time() + timeout
        while True:
            frame = self.grab()
            found, detail = vision.classify(frame)
            hit = found & want
            if hit:
                return sorted(hit)[0], (found, detail)
            if time.time() >= end:
                return None
            time.sleep(interval)

    # ---------- Idle 보장 ----------
    def ensure_idle(self, budget: float = 300.0, booting: bool = False):
        """지금 화면이 Idle(커맨더 칭호 화면)인지 보고, 아니면 알려진 방법으로 복구. 이미 Idle이면 바로 돌아옴"""
        t0 = time.time()
        launched_at = t0 if booting else None  # booting=True: 방금 게임을 실행한 직후라 로딩 화면을 넉넉히 기다림
        unknown_since = None
        bs_count = 0
        saved = False
        setup_tries = 0
        recovered = False
        last_launch = 0.0
        nav = {}
        while time.time() - t0 < budget:
            frame = self.grab()
            if frame.shape[:2] == (540, 960) and vision.check_state(vision.to_gray(frame), "IDLE")[0]:
                if recovered:
                    self.log("화면 복구", f"완료 ({time.time() - t0:.0f}초)")
                return
            found, detail = vision.classify(frame)
            if "IDLE" in found:
                if recovered:
                    self.log("화면 복구", f"완료 ({time.time() - t0:.0f}초)")
                return
            recovered = True
            now = time.time()
            gray = vision.to_gray(frame)

            if "SIZE_MISMATCH" in found:
                h, w = frame.shape[:2]
                if (w, h) != (540, 960):
                    raise ScreenError(f"화면 크기가 {w}x{h}예요 (가로 960x540이어야 함)")
                # LD 런처(세로) = 게임이 꺼진 상태
                if now - last_launch > 25:
                    self.log("화면 복구", "게임이 꺼져 있어서 실행")
                    self.launch()
                    last_launch = launched_at = now
                    setup_tries = 0
                time.sleep(4)
                continue

            if "DISCONNECT" in found:
                x, y = detail["DISCONNECT"]["dlg_btn_reconnect"][1]
                self.log("화면 복구", "연결 끊김 팝업 → 재연결")
                self.tap(x, y)
                launched_at = now
                time.sleep(4)
                unknown_since = None
                continue
            if "AD" in found:
                x, y = detail["AD"]["ad_x"][1]
                self.log("화면 복구", f"광고 X 버튼 누름 ({x},{y})")
                self.tap(x, y)
                time.sleep(1.5)
                unknown_since = None
                continue
            if vision.best_score(gray, "ad_coin")[0] >= 0.62:
                # 광고 같은데 X를 못 찾음: 평소 위치를 눌러보고 사진 저장 (새 광고 템플릿 추가용)
                self.save_unknown(frame, "광고로 보이지만 X 버튼 템플릿과 안 맞음")
                self.tap(*AD_X_DEFAULT)
                time.sleep(1.5)
                continue
            if "TITLE" in found:
                self.log("화면 복구", "타이틀 화면 → 터치해서 시작")
                self.tap(*TITLE_TOUCH)
                launched_at = now
                time.sleep(5)
                unknown_since = None
                continue
            if "CONFIRM" in found or "SEARCH" in found or "SEARCH_NORESULT" in found \
                    or "POPUP_EMPTY" in found or "POPUP_HOLDER" in found:
                self.tap(*BACK)  # 열려 있는 임명 창들을 닫음
                time.sleep(1.0)
                unknown_since = None
                continue
            if vision.best_score(gray, "idle_header")[0] >= 0.90:
                # 커맨더 권한 화면의 다른 탭 → '커맨더 칭호' 탭으로
                self.tap(*PERM_TAB_TITLE)
                time.sleep(1.5)
                unknown_since = None
                continue
            # ---- 초기 세팅 경로: 꼬인 지점에서 바로 이어서 진행 (게임 실행 직후 화면으로 돌아가지 않음) ----
            def step(key, xy, msg, extra_wait=0.0):
                nav[key] = nav.get(key, 0) + 1
                if nav[key] > 4:
                    self.save_unknown(frame, f"'{key}' 단계가 4번 눌러도 진행되지 않음")
                    raise ScreenError(f"'{msg}' 단계에서 화면이 넘어가지 않아요")
                self.log("화면 복구", f"{msg}")
                self.tap(*xy)
                self.settle(frame)
                if extra_wait:
                    time.sleep(extra_wait)

            if "OCCUPY" in found:
                step("occupy", OCC_OFFICE_BTN, "점령 정보 → 커맨더 집무실")
                unknown_since = None
                continue
            if "BOOKMARK" in found:
                if vision.best_score(gray, "bm_tab_friendly")[0] >= 0.92:
                    step("bm_go", vision.best_score(gray, "bm_go_btn")[1], "북마크 → 세인트 베일 바로가기", extra_wait=2.0)
                else:
                    step("bm_tab", BM_FRIENDLY_TAB, "북마크 → 우호적 탭")
                unknown_since = None
                continue
            if "WORLD" in found:
                if "WM_INFO" in found:
                    step("info", detail["WM_INFO"]["wm_info_btn"][1], "세인트 베일 → 정보")
                elif "SV_VIEW" in found:
                    step("bldg", MAP_CENTER, "세인트 베일 건물 선택")
                else:
                    step("star", BOOKMARK_STAR, "월드 지도 → 북마크")
                unknown_since = None
                continue
            if "HOME" in found:
                step("home", HOME_TO_WORLD, "홈 → 월드")
                unknown_since = None
                continue

            # ---- 모르는 화면 ----
            if unknown_since is None:
                unknown_since = now
                bs_count = 0
                saved = False
                if not self.alive():
                    self.log("화면 복구", "게임 프로세스가 없어서 실행")
                    self.launch()
                    last_launch = launched_at = now
            dur = now - unknown_since
            booting = launched_at is not None and now - launched_at < 240
            grace = 150 if booting else 15
            if dur > grace and not saved:
                self.save_unknown(frame, f"모르는 화면 {dur:.0f}초째")
                saved = True
            if not booting and dur > grace and bs_count < 3 and (dur - grace) > bs_count * 8:
                bs_count += 1
                self.log("화면 복구", f"모르는 화면 → 뒤로가기 {bs_count}/3")
                self.tap(*BACK)
            if dur > grace + 45:
                self.save_unknown(frame, "복구 포기")
                raise ScreenError("알 수 없는 화면에서 벗어나지 못했어요 (logs/unknown 사진 확인)")
            time.sleep(1.0)
        raise ScreenError("Idle 화면 복구 시간 초과")

    def cleanup(self):
        """실패 뒤 뒷정리 (실패해도 조용히)"""
        try:
            self.ensure_idle(budget=45)
        except Exception as e:
            self.log("화면 복구", f"뒷정리 실패 {e!r}")

    # ---------- 임명 단계 ----------
    def slot_is_empty(self, title_no: int) -> bool:
        return vision.slot_empty(vision.to_gray(self.grab()), title_no)

    def wait_slot(self, title_no: int, empty: bool, timeout=5.0) -> bool:
        """Idle 화면에서 슬롯이 기대 상태인지 확인. 화면 전환 중의 옛 프레임에 속지 않도록 0.6초 간격으로 2번 연속 확인"""
        end = time.time() + timeout
        good = 0
        while True:
            frame = self.grab()
            found, _ = vision.classify(frame)
            if "IDLE" in found and vision.slot_empty(vision.to_gray(frame), title_no) == empty:
                good += 1
                if good >= 2:
                    return True
                time.sleep(0.3)
                continue
            good = 0
            if time.time() >= end:
                return False
            time.sleep(0.4)

    def wait_slot_changed(self, title_no: int, before_gray, timeout=6.0) -> bool:
        """원래 보유자가 있던 칸이 Idle 화면에서 다른 내용으로 바뀌었는지 (0.6초 간격 2번 연속 확인)"""
        end = time.time() + timeout
        good = 0
        while True:
            frame = self.grab()
            found, _ = vision.classify(frame)
            if "IDLE" in found and vision.slot_changed(before_gray, vision.to_gray(frame), title_no):
                good += 1
                if good >= 2:
                    return True
                time.sleep(0.3)
                continue
            good = 0
            if time.time() >= end:
                return False
            time.sleep(0.4)

    def type_nick(self, nick: str, tap_input):
        """검색 창이 완전히 자리잡길 기다린 뒤 입력칸을 눌러 포커스를 주고 입력, 글자가 실제로 바뀌었는지 확인.
        안 바뀌면 키보드(ADBKeyboard) 상태를 점검·복구하고 최대 3번 시도"""
        time.sleep(0.8)  # 창이 뜨는 애니메이션 중에 누르면 포커스가 안 잡혀 ADBKeyboard가 죽을 수 있음
        for attempt in (1, 2, 3):
            tap_input()
            time.sleep(0.8)
            before = vision.to_gray(self.grab())
            self.type_text(nick)
            time.sleep(0.7)
            after = vision.to_gray(self.grab())
            if vision.input_changed(before, after):
                if attempt > 1:
                    self.log("화면 확인", f"닉네임 입력 성공 (시도 {attempt}/3)")
                return
            self.log("화면 확인", f"닉네임 입력이 화면에 안 보임 (시도 {attempt}/3)")
            if attempt == 3:
                break
            if self.fix_ime:
                try:
                    self.log("키보드 점검", str(self.fix_ime()))
                except Exception as e:
                    self.log("키보드 점검", f"실패 {e!r}")
            time.sleep(1.5 * attempt)
        try:
            self.save_unknown(self.grab(), "닉네임 입력 실패")
        except Exception:
            pass
        raise ScreenError("닉네임이 입력칸에 입력되지 않았어요")

    def wait_search(self, timeout=8.0):
        """검색 결과 대기: 'result' / 'noresult' / None(시간 초과). 결과 행은 연속 2번 보이면 인정"""
        end = time.time() + timeout
        seen = 0
        while time.time() < end:
            frame = self.grab()
            found, _ = vision.classify(frame)
            if "SEARCH_NORESULT" in found:
                return "noresult"
            if "SEARCH" in found and vision.search_has_result(vision.to_gray(frame)):
                seen += 1
                if seen >= 2:
                    return "result"
            else:
                seen = 0
            time.sleep(0.35)
        return None

    def canary_check(self, tap_input, tap_search):
        """닉네임이 안 나왔을 때: 자슬론을 검색해서 '검색 기능은 정상인지' 확인.
        True = 자슬론은 나옴(검색 정상 → 그 플레이어는 외부 이벤트 중이거나 닉네임이 다름)"""
        self.type_nick(CANARY_NICK, tap_input)
        tap_search()
        return self.wait_search(8.0) == "result"
