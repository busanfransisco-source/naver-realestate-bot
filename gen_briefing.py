# -*- coding: utf-8 -*-
"""
briefing.html 생성 (GitHub Actions용)
------------------------------------
weather-{요일}.txt / fortune-{요일}.txt / realestate-{요일}.txt 를 읽어서,
폰 홈 화면에 즐겨찾기 해두고 매일 아침 열어 버튼 3번만 누르면 카톡에 붙여넣을
텍스트가 바로 클립보드에 복사되는 정적 페이지를 만든다.

버튼 순서: 오늘의 운세 -> 날씨 -> 부동산 뉴스 (사용자가 카톡방에 공유하는 순서)
"""

import html
import json
import re
from pathlib import Path
from datetime import datetime, timezone, timedelta
from daily_rotation import build_rotating_sections

KST = timezone(timedelta(hours=9))
WEEKDAY_EN = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
WEEKDAY_KR = ["월요일", "화요일", "수요일", "목요일", "금요일", "토요일", "일요일"]
WEEKDAY_KR_SHORT = ["월", "화", "수", "목", "금", "토", "일"]


def read_text(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return f.read().strip()
    except FileNotFoundError:
        if path.startswith("analysis"):
            return "(오늘의 분석이 아직 준비되지 않았습니다)"
        return f"(파일을 찾을 수 없습니다: {path})"


FAILURE_PATTERN = re.compile(r"가져오기 실패|가져오지 못했습니다|파일을 찾을 수 없습니다")


def has_fetch_failure(content):
    return bool(FAILURE_PATTERN.search(content or ""))


def read_section_text(prefix, weekday, now=None):
    """실패 문구를 발행하지 않고, 직전 정상 파일이 있으면 그대로 유지한다."""
    if prefix == 'shortnews':
        from quicknews_state import load_report
        return load_report(now=now)
    if prefix == 'fortune':
        from fortune_fetch import load_report
        return load_report(now)
    if prefix == 'weather':
        from weather_fetch import load_report
        return load_report(now)
    if prefix == 'trend':
        from neonet_trend import load_digest
        return load_digest()
    if prefix == 'supplydemand':
        from supply_demand import load_digest
        return load_digest()
    if prefix == 'books':
        from yes24_books import load_digest
        return load_digest()
    current = read_text(f"{prefix}-{weekday}.txt")
    if not has_fetch_failure(current):
        return current

    # 기름값과 환율은 한 박스 안에서 따로 수집한다. 한쪽만 실패했을 때
    # 정상 수집된 나머지 정보까지 통째로 지우지 않는다.
    if prefix == "fuelfx":
        cleaned = "\n".join(
            line for line in current.splitlines() if not has_fetch_failure(line)
        ).strip()
        if cleaned and re.search(r"(?:달러|엔\(100\)|유로|위안|원/L)", cleaned):
            print("fuelfx: 실패한 항목만 제거하고 정상 수집 항목을 발행")
            return cleaned

    # 당일 수집이 실패했더라도 기존 정상 prefix.txt나 직전 요일 자료를 재사용한다.
    # 같은 실행에서 current/prefix가 모두 실패 문구로 바뀐 과거 파일도 건너뛴다.
    weekday_index = WEEKDAY_EN.index(weekday) if weekday in WEEKDAY_EN else 0
    previous_weekdays = [
        WEEKDAY_EN[(weekday_index - offset) % len(WEEKDAY_EN)]
        for offset in range(1, len(WEEKDAY_EN))
    ]
    fallback_paths = [Path(f"{prefix}.txt")]
    fallback_paths.extend(Path(f"{prefix}-{day}.txt") for day in previous_weekdays)
    fallback_paths.extend(sorted(Path(".").glob(f"{prefix}-20??-??-??.txt"), reverse=True))

    seen = set()
    for path in fallback_paths:
        if path in seen:
            continue
        seen.add(path)
        candidate = read_text(str(path))
        if not has_fetch_failure(candidate):
            print(f"{prefix}: 수집 실패 파일 대신 직전 정상 파일 사용 ({path.name})")
            return candidate

    print(f"{prefix}: 정상 대체 파일이 없어 이번 발행에서 비움")
    return ""


def read_transactions_text(today):
    """실거래 박스에는 실제로 오늘 수집된 내용만 표시한다."""
    from transaction_schedule import production_day, off_day_notice, complete_today, report_title
    if not production_day(today):
        return off_day_notice(today)
    title = report_title(today)
    path = Path(f"transactions-{today.isoformat()}.txt")
    if path.exists():
        content = path.read_text(encoding="utf-8").strip()
        if complete_today(content, today):
            return content
    print(f"transactions: {today.isoformat()} 정상 수집 자료가 없어 집계 대기 표시")
    return f"{title}\n\n오늘 신규 등록 실거래가를 수집 중입니다.\n집계가 완료되면 업데이트됩니다."


def analysis_date(content):
    """analysis 파일 안에 적힌 날짜가 오늘 날짜와 일치하는지 확인 (방마다 날짜 형식이 달라 여러 패턴을 시도)"""
    first_lines = "\n".join(line.strip() for line in content.splitlines() if line.strip()).split("\n")[:3]
    first_lines = "\n".join(first_lines)
    m = re.search(r"(\d{4})[-.](\d{1,2})[-.](\d{1,2})", first_lines)
    if not m:
        m = re.search(r"(\d{4})년\s*(\d{1,2})월\s*(\d{1,2})일", first_lines)
    if not m:
        return None
    y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    try:
        return datetime(y, mo, d).date()
    except ValueError:
        return None


def is_fresh_analysis(content, today):
    return analysis_date(content) == today.date() if isinstance(today, datetime) else analysis_date(content) == today


def read_policy_text(prefix, today):
    """Keep the latest dated analysis visible without presenting it as today's work."""
    day = today.date() if isinstance(today, datetime) else today
    valid = []
    for path in sorted(Path('.').glob(f'{prefix}-*.txt')):
        text = read_text(str(path))
        written = analysis_date(text)
        if written and written <= day and len(text) >= 250 and 'https://' in text and not has_fetch_failure(text):
            valid.append((written, text))
    if not valid:
        return '(오늘의 분석이 아직 준비되지 않았습니다)'
    written, text = max(valid, key=lambda item: item[0])
    if written == day:
        return text
    return f'[최근 분석 · 원문 작성일 {written.isoformat()}]\n\n{text}'


SECTIONS = [
    ("fortune", "🔮 오늘의 운세", "fortune"),
    ("weather", "☀️ 날씨", "weather"),
    ("shortnews", "⚡ 오늘의 퀵뉴스", "shortnews"),
    ("subs", "🏗️ 청약 소식", "subs"),
    ("trend", "📈 부동산 주간 시세동향", "trend"),
    ("supplydemand", "🔑 KB부동산 전세수급지수", "supplydemand"),
    ("fuelfx", "⛽ 기름값·환율", "fuelfx"),
    ("metalcoin", "🥇 금·은·코인", "metalcoin"),
    ("books", "📚 주간 베스트셀러", "books"),
    ("realestate", "🏠 부동산 뉴스", "realestate"),
    ("world", "🌏 세계 뉴스", "world"),
    ("finance", "🏦 금융 뉴스", "finance"),
    ("ai", "🤖 AI 뉴스", "ai"),
    ("analysis3", "📰 엘리트 정책분석", "analysis3"),
    ("analysis4", "📰 여러분의 부동산 정책분석", "analysis4"),
    ("analysis5", "📰 월부길 정책분석", "analysis5"),
    ("analysis2", "📰 부알남 정책분석", "analysis2"),
    ("analysis6", "📰 부부투 정책분석", "analysis6"),
    ("analysis1", "📰 비밀노트 정책 분석", "analysis1"),
]

NEW_DATA_SECTIONS = [
    ("seoulcommerce", "📍 서울 주요 상권 · 전날 정오 / 오후 6시"),
    ("cryptofear", "📊 비트코인 공포·탐욕 지수"),
    ("wikiinterest", "📖 경제 주제 읽기 관심도"),
]

# Retired by the user on 2026-12-10. Keep their reserved slots for sender identity.
RETIRED_DATA_KEYS = frozenset(key for key, _ in NEW_DATA_SECTIONS)

# One stable-ID order for the renderer and health/deployment checks.
_STABLE_KEYS = ([key for key, _, _ in SECTIONS if not key.startswith('analysis') and key != 'supplydemand']
             + [f'daily{n}' for n in range(19, 25)] + ['transactions']
             + [key for key, _ in NEW_DATA_SECTIONS]
             + [key for key, _, _ in SECTIONS if key.startswith('analysis')] + ['analysis7', 'supplydemand'])
LIVE_KEYS = [key for key in _STABLE_KEYS if key not in RETIRED_DATA_KEYS]

# The deployed sender verifies each old heading number against its stable ID.
# Keep all 1..29 identities intact; new 30 follows 29 at the bottom.
SLOT_BY_KEY = {key: number for number, key in enumerate(
    [key for key in _STABLE_KEYS if key != 'supplydemand'], 1)}
SLOT_BY_KEY['supplydemand'] = 30
# Reuse only the retired position, never its source identity or sender schedule.
SLOT_BY_KEY['civicbite'] = 20
LIVE_KEYS.insert(LIVE_KEYS.index('analysis3'), 'civicbite')


FIREBASE_CONFIG = {
    "apiKey": "AIzaSyBL3jjmzmNrYjqSc5jzt1F0kcaLLS55bEY",
    "authDomain": "naver-realestate-briefing.firebaseapp.com",
    "projectId": "naver-realestate-briefing",
    "storageBucket": "naver-realestate-briefing.firebasestorage.app",
    "messagingSenderId": "515367104622",
    "appId": "1:515367104622:web:c746a72e7fa0090663767f",
}


GATE_HTML = """<div id="auth-gate" style="position:fixed;inset:0;background:#f4f4f5;z-index:9999;display:flex;align-items:center;justify-content:center;padding:20px;">
  <div style="background:#fff;border-radius:14px;padding:24px;max-width:340px;width:100%;box-shadow:0 1px 3px rgba(0,0,0,0.08);">
    <h2 style="margin:0 0 16px;font-size:18px;text-align:center;">🏠 오늘의 브리핑</h2>
    <div id="gate-loading" style="text-align:center;color:#999;font-size:14px;">확인 중...</div>
    <div id="gate-login" style="display:none;">
      <input id="gate-email" type="email" placeholder="이메일" style="width:100%;padding:10px;margin-bottom:8px;border:1px solid #e5e5e5;border-radius:8px;font-size:14px;box-sizing:border-box;">
      <input id="gate-password" type="password" placeholder="비밀번호" style="width:100%;padding:10px;margin-bottom:12px;border:1px solid #e5e5e5;border-radius:8px;font-size:14px;box-sizing:border-box;">
      <div id="gate-error" style="color:#e11d48;font-size:12px;margin-bottom:8px;display:none;"></div>
      <button id="gate-login-btn" style="width:100%;padding:10px;border:none;border-radius:8px;background:#3b82f6;color:#fff;font-size:14px;font-weight:600;margin-bottom:8px;">로그인</button>
      <button id="gate-signup-btn" style="width:100%;padding:10px;border:1px solid #3b82f6;border-radius:8px;background:#fff;color:#3b82f6;font-size:14px;font-weight:600;">회원가입 신청</button>
    </div>
    <div id="gate-pending" style="display:none;text-align:center;">
      <p style="font-size:14px;color:#555;line-height:1.6;">⏳ 승인 대기중입니다.<br>관리자 승인 후 이용하실 수 있어요.</p>
      <button id="gate-logout-btn" style="margin-top:8px;padding:8px 16px;border:1px solid #ccc;border-radius:8px;background:#fff;color:#555;font-size:13px;">로그아웃</button>
    </div>
  </div>
</div>
"""


GATE_SCRIPT_TEMPLATE = """<script src="https://www.gstatic.com/firebasejs/10.7.1/firebase-app-compat.js"></script>
<script src="https://www.gstatic.com/firebasejs/10.7.1/firebase-auth-compat.js"></script>
<script src="https://www.gstatic.com/firebasejs/10.7.1/firebase-firestore-compat.js"></script>
<script>
(function() {
  var firebaseConfig = __FIREBASE_CONFIG__;
  firebase.initializeApp(firebaseConfig);
  var auth = firebase.auth();
  var db = firebase.firestore();

  function show(id) {
    ['gate-loading', 'gate-login', 'gate-pending'].forEach(function(x) {
      document.getElementById(x).style.display = (x === id) ? 'block' : 'none';
    });
  }

  function revealContent(isAdmin) {
    document.getElementById('auth-gate').style.display = 'none';
    document.getElementById('main-content').style.display = 'block';
    var bar = document.createElement('div');
    bar.style.cssText = 'position:fixed;top:0;left:0;right:0;background:#fff;border-bottom:1px solid #eee;padding:8px 16px;display:flex;justify-content:flex-end;gap:8px;z-index:100;font-size:12px;';
    if (isAdmin) {
      var a = document.createElement('a');
      a.href = 'admin.html';
      a.textContent = '🔑 관리자 승인 페이지';
      a.style.cssText = 'color:#3b82f6;text-decoration:none;font-weight:600;';
      bar.appendChild(a);
    }
    var out = document.createElement('button');
    out.textContent = '로그아웃';
    out.style.cssText = 'border:1px solid #ddd;border-radius:12px;background:#fff;padding:4px 10px;color:#888;';
    out.onclick = function() { auth.signOut(); };
    bar.appendChild(out);
    document.body.insertBefore(bar, document.body.firstChild);
    document.body.style.paddingTop = '40px';
  }

  auth.onAuthStateChanged(function(user) {
    if (!user) { show('gate-login'); return; }
    db.collection('users').doc(user.uid).get().then(function(doc) {
      if (doc.exists && doc.data().approved === true) {
        revealContent(doc.data().isAdmin === true);
      } else {
        show('gate-pending');
      }
    }).catch(function() { show('gate-pending'); });
  });

  document.getElementById('gate-login-btn').addEventListener('click', function() {
    var email = document.getElementById('gate-email').value.trim();
    var pw = document.getElementById('gate-password').value;
    var err = document.getElementById('gate-error');
    err.style.display = 'none';
    auth.signInWithEmailAndPassword(email, pw).catch(function(e) {
      err.textContent = '로그인 실패: 이메일 또는 비밀번호를 확인해주세요.';
      err.style.display = 'block';
    });
  });

  document.getElementById('gate-signup-btn').addEventListener('click', function() {
    var email = document.getElementById('gate-email').value.trim();
    var pw = document.getElementById('gate-password').value;
    var err = document.getElementById('gate-error');
    err.style.display = 'none';
    if (!email || !pw || pw.length < 6) {
      err.textContent = '이메일과 6자 이상 비밀번호를 입력해주세요.';
      err.style.display = 'block';
      return;
    }
    auth.createUserWithEmailAndPassword(email, pw).then(function(cred) {
      return db.collection('users').doc(cred.user.uid).set({
        email: email,
        approved: false,
        isAdmin: false,
        createdAt: firebase.firestore.FieldValue.serverTimestamp()
      });
    }).then(function() {
      show('gate-pending');
    }).catch(function(e) {
      err.textContent = (e.code === 'auth/email-already-in-use') ? '이미 가입된 이메일입니다.' : ('가입 실패: ' + e.message);
      err.style.display = 'block';
    });
  });

  document.getElementById('gate-logout-btn').addEventListener('click', function() {
    auth.signOut();
  });
})();
</script>
"""


def build_html(*, new_data_contents=None):
    """Render 28 active cards. Legacy sources cannot restore retired cards."""
    if new_data_contents is not None:
        required = {key for key, _ in NEW_DATA_SECTIONS}
        if set(new_data_contents) != required or any(
            not isinstance(new_data_contents[key], str) or not new_data_contents[key].strip()
            for key in required
        ):
            raise ValueError("30개 카드 미리보기에는 새 데이터 카드 3개의 본문이 모두 필요합니다")
    now = datetime.now(KST)
    weekday_en = WEEKDAY_EN[now.weekday()]
    weekday_kr = WEEKDAY_KR[now.weekday()]
    date_line = f"{now.year}년 {now.month}월 {now.day}일 {weekday_kr}"
    build_date = now.strftime("%Y-%m-%d")

    section_blocks = []
    core_sections = []
    for key, label, fname_prefix in SECTIONS:
        if key == 'weather':
            from weather_fetch import load_report
            content = load_report(now)
        else:
            content = read_section_text(fname_prefix, weekday_en)
        if key.startswith("analysis"):
            content = read_policy_text(fname_prefix, now)
        core_sections.append((key, label, content))
    # Visible and machine-readable numbers agree without renumbering old IDs.
    ordered = [section for section in core_sections if not section[0].startswith('analysis')]
    ordered.extend(build_rotating_sections(now.date()))
    ordered.append(("transactions", "🏢 전국 신규 등록 실거래가", read_transactions_text(now.date())))
    from civic_bite import TITLE as civic_title, load_report as load_civic_bite
    ordered.append(('civicbite', civic_title, load_civic_bite(now)))
    if new_data_contents is not None:
        ordered.extend((key, label, new_data_contents[key]) for key, label in NEW_DATA_SECTIONS
                       if key not in RETIRED_DATA_KEYS)
    ordered.extend(section for section in core_sections if section[0].startswith('analysis'))
    ordered.append(("analysis7", "📰 부동산 불장의 진실 정책분석", read_policy_text("analysis7", now)))
    ordered.sort(key=lambda section: SLOT_BY_KEY[section[0]])
    for key, label, content in ordered:
        number = SLOT_BY_KEY[key]
        unavailable = ''
        expiry_attribute = ''
        if key == 'transactions':
            from transaction_schedule import production_day, complete_today, low_volume
            if not production_day(now.date()):
                unavailable = '휴재'
            elif low_volume(content, now.date()):
                content = ''
                unavailable = '휴재'
                expiry_attribute = f' data-low-highs-date="{now.date().isoformat()}"'
            elif not complete_today(content, now.date()):
                unavailable = '집계 대기'
        if key == 'seoulcommerce' and '(오늘 임시 배포 · KST)' in content:
            label = '📍 서울 주요 상권 · 오늘 임시 배포'
        content_json = json.dumps(content, ensure_ascii=False)
        content_escaped = html.escape(content)
        preview_markup = f'<textarea id="ta-{key}" class="preview" readonly>{content_escaped}</textarea>'
        if key == 'shortnews':
            from quicknews_sources import render_preview
            preview_markup = (f'<div id="preview-shortnews" class="preview quicknews-preview" role="region" aria-label="오늘의 퀵뉴스 본문">{render_preview(content)}</div>'
                              f'<textarea id="ta-shortnews" class="copy-source" aria-hidden="true" tabindex="-1" readonly>{content_escaped}</textarea>')
        source_credit = ('<p style="font-size:12px;color:#666">출처: <a href="https://data.seoul.go.kr/dataList/OA-22385/A/1/datasetView.do">서울 열린데이터광장</a> · 신한카드</p>' if key == 'seoulcommerce' else '')
        if key in {item[0] for item in NEW_DATA_SECTIONS}:
            from production_data_cards import card_metadata, stored_wiki_snapshot
            metadata = card_metadata(key, content)
            expiry_attribute = f' data-data-card="true" data-expires="{metadata["expiresAtKst"] or ""}"'
            if key == 'wikiinterest' and stored_wiki_snapshot(metadata, now):
                expiry_attribute += ' data-preserve-source="true"'
            if key == 'seoulcommerce' and metadata['sourceDate']:
                daily_end = datetime.fromisoformat(metadata['sourceDate']) + timedelta(days=2 if '(전날 · KST)' in content else 1)
                expiry_attribute += f' data-daily-expires="{daily_end:%Y-%m-%d}T00:00:00+09:00"'
        section_blocks.append(f"""
<section class="card" data-slot="{number}"{expiry_attribute}>
  <div class="card-head">
    <h2>{number}. {label}</h2>
    <button class="copy-btn" onclick="copySection('{key}', this)"{' disabled' if unavailable else ''}>{unavailable or '복사'}</button>
  </div>
  <p class="data-status" style="display:none;color:#a15c00;margin:0 0 8px;font-size:13px;font-weight:600" role="status"></p>
  {preview_markup}
{source_credit}
  <script>window.__content_{key} = {content_json};</script>
</section>""")

    sections_html = "\n".join(section_blocks)
    firebase_config_json = json.dumps(FIREBASE_CONFIG)
    gate_script = GATE_SCRIPT_TEMPLATE.replace("__FIREBASE_CONFIG__", firebase_config_json)

    return f"""<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>오늘의 브리핑</title>
<style>
* {{ box-sizing: border-box; }}
body {{
  margin: 0;
  padding: 16px;
  font-family: -apple-system, BlinkMacSystemFont, "Apple SD Gothic Neo", "Malgun Gothic", sans-serif;
  background: #f4f4f5;
  color: #1a1a1a;
}}
h1 {{
  font-size: 18px;
  margin: 4px 0 16px;
  text-align: center;
  color: #444;
}}
.card {{
  background: #fff;
  border-radius: 14px;
  padding: 14px;
  margin-bottom: 14px;
  box-shadow: 0 1px 3px rgba(0,0,0,0.08);
}}
.card-head {{
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 8px;
}}
.card-head h2 {{
  font-size: 17px;
  word-break: keep-all;
  overflow-wrap: anywhere;
  text-wrap: balance;
  margin: 0;
}}
.update-time {{
  text-align: center;
  font-size: 12px;
  color: #999;
  margin: -12px 0 16px;
}}
.copy-btn {{
  font-size: 15px;
  font-weight: 600;
  padding: 10px 20px;
  border: none;
  border-radius: 10px;
  background: #3b82f6;
  color: #fff;
  cursor: pointer;
  flex: none;
  min-width: 84px;
  min-height: 44px;
  padding-inline: 12px;
  white-space: nowrap;
}}
.copy-btn:disabled {{
  background: #e2e8f0;
  color: #334155;
  cursor: default;
}}
.copy-btn.copied {{
  background: #22c55e;
}}
.preview {{
  width: 100%;
  height: 130px;
  resize: vertical;
  font-size: 13px;
  line-height: 1.5;
  color: #555;
  border: 1px solid #e5e5e5;
  border-radius: 8px;
  padding: 8px;
  background: #fafafa;
  white-space: pre-wrap;
}}
.quicknews-preview {{ height: 320px; overflow: auto; }}
.news-source-link {{ color: #2563eb; text-decoration: underline; word-break: break-all; }}
.copy-source {{ position: absolute; left: -10000px; width: 1px; height: 1px; opacity: 0; }}
</style>
</head>
<body>
{GATE_HTML}
<div id="main-content" style="display:none;">
<h1>📅 {date_line}</h1>
<p class="update-time">🕐 마지막 업데이트: {now.month}월 {now.day}일 {now.strftime('%H:%M')}</p>
{sections_html}
</div>

<script>
// 홈 화면/사파리가 옛 사본을 보여줄 때: 페이지 날짜가 오늘과 다르면 캐시를 우회해 1회 다시 불러온다
var BUILD_DATE = '{build_date}';
(function() {{
  var d = new Date();
  var today = d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0');
  if (today !== BUILD_DATE && location.search.indexOf('r=') === -1) {{
    location.replace(location.pathname + '?r=' + Date.now());
  }}
}})();

function markCopied(btn) {{
  if (btn.disabled || btn.classList.contains("copied")) return;
  const original = btn.textContent;
  btn.textContent = '복사됨';
  btn.classList.add('copied');
  setTimeout(() => {{
    if (!btn.disabled) btn.textContent = original;
    btn.classList.remove('copied');
  }}, 1200);
}}

async function copySection(key, btn) {{
  refreshDataCardExpiry();
  if (btn.disabled || btn.dataset.copying || btn.classList.contains("copied")) return;
  btn.dataset.copying = '1';
  btn.setAttribute('aria-busy', 'true');
  try {{
    await writeSection(key, btn);
  }} finally {{
    delete btn.dataset.copying;
    btn.removeAttribute('aria-busy');
  }}
}}

async function writeSection(key, btn) {{
  const ta = document.getElementById('ta-' + key);
  const previewValue = ta.value;
  const text = window['__content_' + key] || previewValue;
  // Prefer the actual clipboard API; some embedded browsers return true from
  // execCommand without changing the clipboard. Bound permission waits.
  if (navigator.clipboard && navigator.clipboard.writeText) {{
    let timer;
    try {{
      await Promise.race([
        navigator.clipboard.writeText(text),
        new Promise((resolve, reject) => {{
          timer = setTimeout(() => reject(new Error('clipboard timeout')), 1500);
        }})
      ]);
      markCopied(btn);
      return;
    }} catch (e) {{
      // Older browsers and denied permissions retain the existing fallback.
    }} finally {{
      clearTimeout(timer);
    }}
  }}
  const previousStyle = ta.style.cssText;
  ta.value = text;
  let copied = false;
  try {{
    ta.style.position = 'fixed';
    ta.style.top = '0';
    ta.focus();
    ta.select();
    ta.setSelectionRange(0, ta.value.length);
    copied = document.execCommand('copy');
  }} catch (e) {{
    copied = false;
  }} finally {{
    ta.value = previewValue;
    ta.style.cssText = previousStyle;
  }}
  if (copied) {{
    markCopied(btn);
  }} else {{
    alert('복사에 실패했습니다. 아래 미리보기 텍스트를 직접 길게 눌러 복사해주세요.');
  }}
}}

function refreshDataCardExpiry() {{
  document.querySelectorAll('[data-data-card]').forEach(card => {{
    const expiry = Date.parse(card.dataset.dailyExpires || card.dataset.expires);
    if (!Number.isFinite(expiry) || Date.now() >= expiry) {{
      const ta = card.querySelector('textarea');
      const key = ta.id.slice(3);
      if (key === 'wikiinterest' && card.dataset.preserveSource === 'true' && Number.isFinite(expiry)) {{
        const notice = '🕒 최근 확보 자료 · 원자료 갱신 지연\\n자동공유 보류 · 아래 집계 마감일을 확인해 주세요.';
        if (!ta.value.includes(notice)) {{
          const split = ta.value.indexOf('\\n');
          ta.value = ta.value.slice(0, split) + '\\n\\n' + notice + '\\n' + ta.value.slice(split + 1).replace(/^\\n+/, '');
        }}
        window['__content_' + key] = ta.value;
        const button = card.querySelector('.copy-btn');
        button.disabled = false;
        button.textContent = '이전 자료 복사';
        return;
      }}
      if (key === 'seoulcommerce' && Number.isFinite(expiry) && !ta.value.includes('집계 대기')) {{
        const status = card.querySelector('.data-status');
        status.textContent = '';
        status.style.display = 'none';
        window['__content_' + key] = ta.value;
        const button = card.querySelector('.copy-btn');
        button.disabled = false;
        button.textContent = '이전 자료 복사';
        return;
      }}
      const pending = !Number.isFinite(expiry) && ta.value.includes('집계 대기')
        ? ta.value
        : '집계 대기 · 원자료 유효시간이 지났습니다.\\n최신 원자료 검증 후 업데이트됩니다.\\n자동공유 비활성';
      ta.value = pending;
      window['__content_' + key] = pending;
      const button = card.querySelector('.copy-btn');
      button.disabled = true;
      button.textContent = '집계 대기';
    }}
  }});
}}
refreshDataCardExpiry();
setInterval(refreshDataCardExpiry, 15000);
</script>

{gate_script}
</body>
</html>
"""


def main():
    html_content = build_html()
    with open("briefing.html", "w", encoding="utf-8") as f:
        f.write(html_content)
    print("briefing.html 생성 완료")


if __name__ == "__main__":
    main()
