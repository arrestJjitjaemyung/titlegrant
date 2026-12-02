"""화면 판별 (960x540 가로 화면 전용). bot.py·screen.py에서 사용.

판별 방식: 그레이스케일 템플릿 매칭(cv2.matchTemplate)
 - 고정 위치 UI는 원래 위치 주변(ROI)만 검색 → 빠르고 오탐 적음
 - 위치가 바뀔 수 있는 팝업/버튼은 전체 화면 또는 지정 영역에서 검색
 - 광고 X 버튼은 ad_x*.png 여러 장을 허용 (X 위치가 다른 광고가 나오면 템플릿만 추가하면 됨)
"""
import json
from pathlib import Path

import cv2

TDIR = Path(__file__).parent / "templates"
MARGIN = 14
W, H = 960, 540

BOXES = {k: tuple(v) for k, v in json.loads((TDIR / "boxes.json").read_text("utf-8")).items()}
TEMPLATES = {p.stem: cv2.imread(str(p), cv2.IMREAD_GRAYSCALE) for p in TDIR.glob("*.png")}
for _k in [k for k, v in TEMPLATES.items() if v is None]:
    del TEMPLATES[_k]

# 이름: (검색 영역, 통과 점수). 검색 영역: "fixed"=원래 위치 주변, "full"=전체, (x1,y1,x2,y2)=지정 영역
AD_REGION = (560, 40, 960, 260)
COIN_REGION = (560, 0, 960, 115)  # 광고 뒤 상단 코인 바: 광고마다 가로 위치가 달라서(약 670~780) 띠 전체에서 찾음
SPEC = {
    "idle_header": ("fixed", 0.90), "idle_tab": ("fixed", 0.90), "idle_caption": ("fixed", 0.90), "idle_honor": ("fixed", 0.90),
    "slot_empty": ("full", 0.90),
    "ad_coin": (COIN_REGION, 0.62), "ad_x": (AD_REGION, 0.80),
    "dlg_title_alarm": ("full", 0.90), "dlg_btn_reconnect": ("full", 0.90), "dlg_msg_forced": ("full", 0.90),
    "title_logo": ("fixed", 0.80), "title_login": ("fixed", 0.85),
    "home_vip": ("fixed", 0.90), "home_bottom": ("fixed", 0.85), "home_field": ("fixed", 0.85), "world_base": ("fixed", 0.85),
    "bm_title": ("full", 0.90), "bm_tab_friendly": ("full", 0.92), "bm_go_btn": ("full", 0.90),
    "occ_tab": ("full", 0.90), "occ_btn": ("full", 0.90), "wm_info_btn": ("full", 0.90), "sv_label": ("full", 0.88),
    "search_title": ("full", 0.90), "search_noresult": ("full", 0.90), "search_btn": ("full", 0.85),
    "appoint_btn": ("full", 0.90), "appoint_btn_holder": ("full", 0.90), "release_btn": ("full", 0.90),
    "confirm_title": ("full", 0.90), "confirm_ok": ("full", 0.90), "confirm_cancel": ("full", 0.90),
}


def _spec(name):
    # ad_x2, sv_label2 처럼 숫자가 붙은 변형 템플릿은 숫자를 뗀 이름과 같은 설정
    return SPEC.get(name) or SPEC[name.rstrip("0123456789")]


# 화면 상태: 모든 템플릿이 통과해야 해당 상태 (ad_x* 는 여러 장 중 하나만 통과하면 됨)
STATES = {
    "IDLE": ["idle_header", "idle_tab", "idle_caption", "idle_honor"],
    "DISCONNECT": ["dlg_title_alarm", "dlg_btn_reconnect"],
    "TITLE": ["title_logo", "title_login"],
    "HOME": ["home_vip", "home_bottom", "home_field"],
    "WORLD": ["home_vip", "home_bottom", "world_base"],
    "SEARCH": ["search_title", "search_btn"],
    "SEARCH_NORESULT": ["search_title", "search_noresult"],
    "POPUP_EMPTY": ["appoint_btn"],
    "POPUP_HOLDER": ["appoint_btn_holder", "release_btn"],
    "CONFIRM": ["confirm_title", "confirm_ok", "confirm_cancel"],
    "BOOKMARK": ["bm_title"],
    "OCCUPY": ["occ_tab", "occ_btn"],
    "WM_INFO": ["wm_info_btn"],
    "SV_VIEW": ["sv_label"],
}


def to_gray(frame):
    return cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY) if frame.ndim == 3 else frame


def score(gray, name):
    """템플릿 하나의 (최고 점수, 중심 좌표)"""
    t = TEMPLATES[name]
    region, _ = _spec(name)
    th, tw = t.shape
    ox = oy = 0
    img = gray
    if region == "fixed":
        x1, y1, x2, y2 = BOXES[name]
        ox, oy = max(0, x1 - MARGIN), max(0, y1 - MARGIN)
        img = gray[oy:min(H, y2 + MARGIN), ox:min(W, x2 + MARGIN)]
    elif region != "full":
        x1, y1, x2, y2 = region
        ox, oy = x1, y1
        img = gray[y1:y2, x1:x2]
    res = cv2.matchTemplate(img, t, cv2.TM_CCOEFF_NORMED)
    _, mx, _, loc = cv2.minMaxLoc(res)
    return mx, (ox + loc[0] + tw // 2, oy + loc[1] + th // 2)


def best_score(gray, base):
    """base, base2, base3 ... 중 가장 잘 맞는 것 (점수, 중심좌표)"""
    names = [n for n in TEMPLATES if n == base or (n.startswith(base) and n[len(base):].isdigit())]
    return max((score(gray, n) for n in names), key=lambda s: s[0], default=(0.0, (0, 0)))


def check_state(gray, state):
    """한 상태만 검사 (Idle 확인처럼 자주 쓰는 경우 빠르게). (일치 여부, {템플릿: (점수, 좌표)})"""
    got = {}
    for n in STATES[state]:
        got[n] = best_score(gray, n)
        if got[n][0] < _spec(n)[1]:
            return False, got
    return True, got


def classify(frame):
    """frame -> (상태 집합, 상세). 960x540이 아니면 {'SIZE_MISMATCH'} (예: LD 런처 세로 화면)"""
    gray = to_gray(frame)
    h, w = gray.shape
    if (w, h) != (W, H):
        return {"SIZE_MISMATCH"}, {}
    found, detail = set(), {}
    cache = {}
    for st, names in STATES.items():
        ok = True
        for n in names:
            if n not in cache:
                cache[n] = best_score(gray, n)
            if cache[n][0] < _spec(n)[1]:
                ok = False
                break
        if ok:
            found.add(st)
            detail[st] = {n: cache[n] for n in names}
    ad = ad_popup(gray, cache)
    if ad:
        found.add("AD")
        detail["AD"] = ad
    return found, detail


AD_X_DEFAULT = (891, 134)


def ad_popup(gray, cache=None):
    """광고 팝업 판별: ①우상단 영역에서 광고 X 모양이 거의 완벽히 일치(0.93 이상, 위치는 달라도 됨: y≈94, 134 확인),
    ②X가 어느 정도 비슷(0.80 이상)하고 뒤쪽 상단 코인 바도 보임. 다른 팝업의 X 모양은 최고 0.80이라 ①에 안 걸림.
    맞으면 {'ad_x': (점수, 좌표)}"""
    cache = cache if cache is not None else {}
    for n in ("ad_x", "ad_coin"):
        if n not in cache:
            cache[n] = best_score(gray, n)
    xs, xy = cache["ad_x"]
    cs = cache["ad_coin"][0]
    if (xs >= 0.80 and cs >= 0.62) or xs >= 0.93:
        return {"ad_x": cache["ad_x"]}
    return None


# 칭호 슬롯 (KEYS의 1~6번 위치와 같은 칸) 이름줄 주변
SLOT_BOXES = {1: (455, 168, 640, 208), 6: (735, 168, 920, 208), 3: (455, 273, 640, 313),
              5: (735, 273, 920, 313), 4: (455, 378, 640, 418), 2: (735, 378, 920, 418)}


def slot_empty(gray, title_no) -> bool:
    """Idle 화면에서 해당 칭호 칸이 '미임명'이면 True"""
    x1, y1, x2, y2 = SLOT_BOXES[title_no]
    res = cv2.matchTemplate(gray[y1:y2, x1:x2], TEMPLATES["slot_empty"], cv2.TM_CCOEFF_NORMED)
    return float(res.max()) >= 0.90


# 칸 전체(초상화+이름): 보유자가 바뀌면 초상화도 달라져서 이름 글자 한두 개 차이보다 훨씬 확실히 구분됨
SLOT_FULL = {1: (380, 128, 650, 222), 6: (660, 128, 930, 222), 3: (380, 233, 650, 327),
             5: (660, 233, 930, 327), 4: (380, 338, 650, 432), 2: (660, 338, 930, 432)}


def slot_changed(before_gray, after_gray, title_no) -> bool:
    """이미 보유자가 있던 칸에 새로 임명했을 때: 그 칸(초상화+이름)이 전후로 달라졌는지.
    글자를 읽지 않고 픽셀 변화량만 봄 (글자 한 개만 달라도 보통 수십 픽셀 이상 변함)"""
    x1, y1, x2, y2 = SLOT_FULL[title_no]
    a = before_gray[y1:y2, x1:x2].astype("int16")
    b = after_gray[y1:y2, x1:x2].astype("int16")
    return int((abs(a - b) > 40).sum()) > 25


def search_has_result(gray) -> bool:
    """지휘관 검색 팝업에서 결과 행(아바타)이 떴는지: 비었을 땐 이 영역이 거의 평평함"""
    return float(gray[212:268, 255:330].std()) > 15


def input_changed(before_gray, after_gray) -> bool:
    """검색 입력칸 글자가 바뀌었는지 (입력 성공 확인). 글자 모양이 크게 다른 픽셀 수로 판단"""
    a = before_gray[108:136, 225:665].astype("int16")
    b = after_gray[108:136, 225:665].astype("int16")
    return int((abs(a - b) > 40).sum()) > 60
