"""
法令の更新を集めて、
  1. 週1回、GitHub Issue（→メール通知）で知らせる
  2. GitHub Pages のページ（docs/）を書きかえる
スクリプト。

データ元: e-Gov 法令API「更新法令一覧取得API」
  https://laws.e-gov.go.jp/api/1/updatelawlists/{yyyyMMdd}

ルール:
  - メール（Issue）: 「法律」は全部、政令・省令などは KEYWORDS に当てはまるものだけ
  - ページ: e-Gov で更新されたものを全部載せる
  - 同じ改正法でまとめて改正された法令は、1つにまとめて表示する

環境変数:
  DAYS        何日分さかのぼって取るか（ふだんは7。はじめて動かすときは365など）
  MAKE_ISSUE  "0" にすると Issue（メール）を作らない（さかのぼって取るとき用）
  DRY_RUN     何か入れると Issue を作らず、内容を表示するだけ
"""

import json
import os
import sys
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path

JST = timezone(timedelta(hours=9))
API = "https://laws.e-gov.go.jp/api/1/updatelawlists/{date}"

ROOT = Path(__file__).resolve().parent
DAYS_DIR = ROOT / "data" / "days"      # 1日ごとの取得結果
DOCS_DIR = ROOT / "docs"               # GitHub Pages で公開するフォルダ

# 政令・省令などをメールで知らせる対象にするキーワード（法令名・改正法名に含まれていれば対象）。
# 増やしたり減らしたりしてOK。ページには関係なく全部載ります。
KEYWORDS = [
    "食品", "添加物", "農薬", "肥料", "飼料", "残留",
    "水道", "水質", "化学物質", "放射", "土壌", "大気汚染", "廃棄物", "環境基本",
    "健康増進", "栄養", "消費者", "景品表示", "遺伝子", "有機農業", "有機食品", "家畜", "食鳥", "と畜",
]

MAX_NAMES_PER_GROUP = 8  # メールで、1つの改正法で改正された法令名を何件まで並べるか


# ---------------------------------------------------------------- 取得

def fetch_day(date_str):
    """指定日(yyyyMMdd)の更新法令一覧を返す。更新がない日は空リスト。"""
    url = API.format(date=date_str)
    req = urllib.request.Request(url, headers={"User-Agent": "law-watch (personal notifier)"})
    try:
        with urllib.request.urlopen(req, timeout=60) as res:
            body = res.read()
    except urllib.error.HTTPError as e:
        if e.code == 404:  # 更新がない日は404が返ることがある
            return []
        raise
    root = ET.fromstring(body)
    items = []
    for info in root.iter("LawNameListInfo"):
        get = lambda tag: (info.findtext(tag) or "").strip()
        items.append({
            "date": date_str,
            "type": get("LawTypeName"),
            "name": get("LawName"),
            "num": get("LawNo"),
            "amend_name": get("AmendName"),
            "amend_num": get("AmendNo"),
            "amend_date": get("AmendPromulgationDate"),
            "enforce_date": get("EnforcementDate"),
            "enforced": get("EnforcementFlg") == "0",
            "law_id": get("LawId"),
        })
    return items


def save_day(date_str, items):
    DAYS_DIR.mkdir(parents=True, exist_ok=True)
    path = DAYS_DIR / f"{date_str}.json"
    path.write_text(json.dumps(items, ensure_ascii=False, indent=1), encoding="utf-8")


def load_all_days():
    items = []
    if DAYS_DIR.exists():
        for p in sorted(DAYS_DIR.glob("*.json")):
            try:
                items.extend(json.loads(p.read_text(encoding="utf-8")))
            except Exception as e:
                print(f"{p.name}: 読めませんでした {e}")
    return items


# ---------------------------------------------------------------- 共通

def group_key(it):
    """同じ改正（または新しい法令）をまとめるためのキー。"""
    if it["amend_name"] and it["amend_name"] != it["name"]:
        return it["amend_num"] or it["amend_name"]
    return it["num"] or it["name"]


def is_new_law(it):
    return not it["amend_name"] or it["amend_name"] == it["name"]


def fmt_date(d):
    return f"{d[0:4]}/{d[4:6]}/{d[6:8]}" if len(d) == 8 and d.isdigit() else d


# ---------------------------------------------------------------- メール（Issue）

def is_target(item):
    if item["type"] == "法律":
        return True
    text = item["name"] + " " + item["amend_name"]
    return any(k in text for k in KEYWORDS)


def law_link(item):
    if item["law_id"]:
        return f"[{item['name']}](https://laws.e-gov.go.jp/law/{item['law_id']})"
    return item["name"]


def build_body(items, start, end, today, page_url):
    groups = {}
    for it in items:
        key = it["amend_name"] or it["name"]
        groups.setdefault(key, []).append(it)

    def is_upcoming(its):
        return any(i["enforce_date"] > today for i in its if len(i["enforce_date"]) == 8)

    def group_rank(entry):
        key, its = entry
        has_law = any(i["type"] == "法律" for i in its)
        return (0 if has_law else 1, key)

    def render(key, its):
        out = []
        first = its[0]
        is_new = is_new_law(first)
        label = "新規" if is_new else "改正"
        head = f"### 【{label}】{key}"
        if first["amend_num"] and not is_new:
            head += f"({first['amend_num']})"
        out.append(head)
        meta = []
        if first["amend_date"]:
            meta.append(f"公布 {fmt_date(first['amend_date'])}")
        dates = sorted({i["enforce_date"] for i in its if len(i["enforce_date"]) == 8})
        if dates:
            parts = [fmt_date(d) + ("(予定)" if d > today else "") for d in dates]
            meta.append("施行 " + "・".join(parts))
        if meta:
            out.append("- " + " / ".join(meta))
        uniq, seen = [], set()
        for i in its:
            k = i["law_id"] or i["name"]
            if k not in seen:
                seen.add(k)
                uniq.append(i)
        if not is_new:
            shown = uniq[:MAX_NAMES_PER_GROUP]
            names = "、".join(f"{law_link(i)}({i['type']})" for i in shown)
            more = f" ほか{len(uniq) - len(shown)}件" if len(uniq) > len(shown) else ""
            out.append(f"- 改正された法令:{names}{more}")
        else:
            out.append(f"- {law_link(first)}({first['type']})")
        out.append("")
        return out

    ordered = sorted(groups.items(), key=group_rank)
    upcoming = [g for g in ordered if is_upcoming(g[1])]
    started = [g for g in ordered if not is_upcoming(g[1])]

    lines = [
        f"{fmt_date(start)} 〜 {fmt_date(end)} に e-Gov に反映された法令の更新です。",
        "",
        "- 法律:すべて",
        "- 政令・省令など:キーワードに当てはまるものだけ",
    ]
    if page_url:
        lines.append(f"- 全部の更新はページで見られます:{page_url}")
    lines.append("")
    if upcoming:
        lines.append(f"## これから始まること({len(upcoming)}件)")
        lines.append("公布されて、施行はこれからのもの。")
        lines.append("")
        for key, its in upcoming:
            lines.extend(render(key, its))
    if started:
        lines.append(f"## 始まったこと({len(started)}件)")
        lines.append("施行されて、e-Govの本文が書き換わったもの。")
        lines.append("")
        for key, its in started:
            lines.extend(render(key, its))

    lines.append("---")
    lines.append("e-Govへの反映は、官報での公布より数日〜数週間遅れることがあります。")
    owner = os.environ.get("NOTIFY_USER", "").strip()
    if owner:
        lines.append(f"@{owner}")
    body = "\n".join(lines)
    if len(body) > 60000:
        body = body[:60000] + "\n\n(長すぎるため途中で省略しました)"
    return body, len(groups)


def create_issue(title, body):
    repo = os.environ["GITHUB_REPOSITORY"]
    token = os.environ["GITHUB_TOKEN"]
    req = urllib.request.Request(
        f"https://api.github.com/repos/{repo}/issues",
        data=json.dumps({"title": title, "body": body}).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as res:
        print("Issue created:", json.load(res).get("html_url"))


# ---------------------------------------------------------------- ページ用データ

def build_site_data(all_items, now):
    """docs/data.json を作る。ページはこれを読んで表示する。"""
    # 同じ日に同じ内容が重なって入らないようにする
    seen, items = set(), []
    for it in all_items:
        k = (it["date"], it["law_id"], it["name"], it["amend_num"], it["amend_name"], it["enforce_date"])
        if k not in seen:
            seen.add(k)
            items.append(it)

    groups = {}
    for it in items:
        key = group_key(it)
        g = groups.get(key)
        if g is None:
            new = is_new_law(it)
            g = groups[key] = {
                "key": key,
                "title": it["name"] if new else it["amend_name"],
                "new": new,
                "num": it["num"] if new else it["amend_num"],
                "promulgated": it["amend_date"],
                "enforce": set(),
                "seen": set(),
                "laws": {},
                "n": 0,
            }
        g["n"] += 1
        g["seen"].add(it["date"])
        if len(it["enforce_date"]) == 8:
            g["enforce"].add(it["enforce_date"])
        if not g["promulgated"] and it["amend_date"]:
            g["promulgated"] = it["amend_date"]
        lk = it["law_id"] or it["name"]
        g["laws"].setdefault(lk, {"name": it["name"], "type": it["type"], "id": it["law_id"]})

    out_groups = []
    for g in groups.values():
        out_groups.append({
            "key": g["key"],
            "title": g["title"],
            "new": g["new"],
            "num": g["num"],
            "promulgated": g["promulgated"],
            "enforce": sorted(g["enforce"]),
            "first_seen": min(g["seen"]),
            "laws": list(g["laws"].values()),
            "n": g["n"],
        })
    out_groups.sort(key=lambda x: x["first_seen"], reverse=True)

    # 年ごとの件数（法令の書きかえの数・改正のまとまりの数）
    years = {}
    for it in items:
        y = it["date"][:4]
        years.setdefault(y, {"items": 0, "groups": set()})
        years[y]["items"] += 1
        years[y]["groups"].add(group_key(it))
    years = {y: {"items": v["items"], "groups": len(v["groups"])} for y, v in years.items()}

    days = sorted({it["date"] for it in items})
    fetched = sorted(p.stem for p in DAYS_DIR.glob("*.json")) if DAYS_DIR.exists() else []
    data = {
        "updated": now.strftime("%Y-%m-%d %H:%M"),
        "from": fetched[0] if fetched else (days[0] if days else ""),
        "to": fetched[-1] if fetched else (days[-1] if days else ""),
        "years": years,
        "groups": out_groups,
    }
    DOCS_DIR.mkdir(parents=True, exist_ok=True)
    (DOCS_DIR / "data.json").write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    notes = DOCS_DIR / "notes.json"
    if not notes.exists():
        notes.write_text("{}\n", encoding="utf-8")
    print(f"ページ用データ: 更新 {len(items)}件 / まとまり {len(out_groups)}件")


# ---------------------------------------------------------------- 本体

def main():
    days = int(os.environ.get("DAYS") or 7)
    make_issue = os.environ.get("MAKE_ISSUE", "1") != "0"
    now = datetime.now(JST)
    today = now.date()
    dates = [today - timedelta(days=n) for n in range(days, 0, -1)]  # 昨日までの days 日分

    items, failed = [], []
    for d in dates:
        ds = d.strftime("%Y%m%d")
        try:
            day_items = fetch_day(ds)
            print(f"{ds}: {len(day_items)}件")
            save_day(ds, day_items)
            items.extend(day_items)
        except Exception as e:
            print(f"{ds}: 取得失敗 {e}")
            failed.append(ds)
        time.sleep(1)

    if failed and len(failed) == len(dates):
        print("すべての日の取得に失敗しました")
        sys.exit(1)

    # ページは、これまでに集めた全部の日から作り直す
    build_site_data(load_all_days(), now)

    if not make_issue:
        print("MAKE_ISSUE=0 なので、Issue（メール）は作りません")
        return

    # メール（Issue）は、今回取った分だけ。最後の7日分だけにしぼる
    week = {d.strftime("%Y%m%d") for d in dates[-7:]}
    targets = [i for i in items if is_target(i) and i["date"] in week]
    wdates = sorted(week)
    start, end = wdates[0], wdates[-1]
    print(f"今週 {sum(1 for i in items if i['date'] in week)}件のうち、メールで知らせる対象 {len(targets)}件")
    if not targets:
        print("今週は知らせる更新がありませんでした(Issueは作りません)")
        return

    repo = os.environ.get("GITHUB_REPOSITORY", "")
    page_url = ""
    if "/" in repo:
        owner, name = repo.split("/", 1)
        page_url = f"https://{owner.lower()}.github.io/{name}/"
    body, n_groups = build_body(targets, start, end, today.strftime("%Y%m%d"), page_url)
    if failed:
        body = f"※ 取得できなかった日があります:{', '.join(fmt_date(f) for f in failed)}\n\n" + body
    title = f"法令の動き {fmt_date(start)}〜{fmt_date(end)}({n_groups}件)"

    if os.environ.get("DRY_RUN"):
        print(title)
        print(body)
        return
    create_issue(title, body)


if __name__ == "__main__":
    main()
