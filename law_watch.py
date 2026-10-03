"""
法令の更新を週1回まとめて、GitHub Issue(→メール通知)で知らせるスクリプト。

データ元: e-Gov 法令API「更新法令一覧取得API」
  https://laws.e-gov.go.jp/api/1/updatelawlists/{yyyyMMdd}

ルール:
  - 「法律」は全部知らせる
  - 政令・省令などは、下の KEYWORDS を名前に含むものだけ知らせる
  - 同じ改正法でまとめて改正された法令は、1つにまとめて表示する
"""

import json
import os
import sys
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone

JST = timezone(timedelta(hours=9))
API = "https://laws.e-gov.go.jp/api/1/updatelawlists/{date}"

# 政令・省令などを知らせる対象にするキーワード(法令名・改正法名に含まれていれば対象)。
# 増やしたり減らしたりしてOK。
KEYWORDS = [
    "食品", "添加物", "農薬", "肥料", "飼料", "残留",
    "水道", "水質", "化学物質", "放射", "土壌", "大気汚染", "廃棄物", "環境基本",
    "健康増進", "栄養", "消費者", "景品表示", "遺伝子", "有機農業", "有機食品", "家畜", "食鳥", "と畜",
]

MAX_NAMES_PER_GROUP = 8  # 1つの改正法で改正された法令名を何件まで並べるか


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
            "law_id": get("LawId"),
        })
    return items


def name_hits(name):
    return any(k in name for k in KEYWORDS)


def is_target(item):
    if item["type"] == "法律":
        return True
    text = item["name"] + " " + item["amend_name"]
    return any(k in text for k in KEYWORDS)


def fmt_date(d):
    return f"{d[0:4]}/{d[4:6]}/{d[6:8]}" if len(d) == 8 and d.isdigit() else d


def law_link(item):
    if item["law_id"]:
        return f"[{item['name']}](https://laws.e-gov.go.jp/law/{item['law_id']})"
    return item["name"]


def build_body(items, start, end, today):
    # 改正法ごとにまとめる(新しく制定された法令は、その法令自身でまとめる)
    groups = {}
    for it in items:
        key = it["amend_name"] or it["name"]
        groups.setdefault(key, []).append(it)

    def is_upcoming(its):
        # 施行日が今日より後のものが1つでもあれば「これから始まること」
        return any(i["enforce_date"] > today for i in its if len(i["enforce_date"]) == 8)

    def group_rank(entry):
        key, its = entry
        has_law = any(i["type"] == "法律" for i in its)
        return (0 if has_law else 1, key)

    def render(key, its):
        out = []
        first = its[0]
        is_new = not first["amend_name"] or first["amend_name"] == first["name"]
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
        # 同じ法令が何度も出てくるのをまとめる
        uniq = []
        seen = set()
        for i in its:
            k = i["law_id"] or i["name"]
            if k not in seen:
                seen.add(k)
                uniq.append(i)
        if not is_new:
            # 法律そのもの、または名前がキーワードに当てはまる法令だけを並べ、
            # それ以外(改正法の名前だけで引っかかった関係ない法令)は件数だけにする
            main = [i for i in uniq if i["type"] == "法律" or name_hits(i["name"])]
            if not main:
                main = uniq
            shown = main[:MAX_NAMES_PER_GROUP]
            names = "、".join(f"{law_link(i)}({i['type']})" for i in shown)
            rest = len(uniq) - len(shown)
            more = f" ほか関連{rest}件" if rest > 0 else ""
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
        "",
    ]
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


def main():
    days = int(os.environ.get("DAYS") or 7)
    today = datetime.now(JST).date()
    dates = [today - timedelta(days=n) for n in range(days, 0, -1)]  # 昨日までの days 日分

    items = []
    failed = []
    for d in dates:
        ds = d.strftime("%Y%m%d")
        try:
            day_items = fetch_day(ds)
            print(f"{ds}: {len(day_items)}件")
            items.extend(day_items)
        except Exception as e:
            print(f"{ds}: 取得失敗 {e}")
            failed.append(ds)
        time.sleep(1)

    targets = [i for i in items if is_target(i)]
    start, end = dates[0].strftime("%Y%m%d"), dates[-1].strftime("%Y%m%d")
    print(f"全{len(items)}件のうち、知らせる対象 {len(targets)}件")

    if failed and len(failed) == len(dates):
        print("すべての日の取得に失敗しました")
        sys.exit(1)

    if not targets:
        print("今週は知らせる更新がありませんでした(Issueは作りません)")
        return

    body, n_groups = build_body(targets, start, end, today.strftime("%Y%m%d"))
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
