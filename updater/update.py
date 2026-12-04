"""자동 갱신 프로그램: 리추얼 기록·과제 목록·(선택) 출석 수치 → 수치 섹션 + 능력별 문단 후보.

같은 입력에는 같은 출력(바이트 단위)이 나온다. 시각·난수·AI 호출을 쓰지 않는다.
사용: python update.py <입력폴더> <출력폴더> [--apply ../index.html]
      python update.py --selftest <입력폴더>
"""
import datetime
import hashlib
import html
import json
import pathlib
import re
import sys
import tempfile

ABILITIES = {
    # 능력: (후보를 찾을 줄 이름, 키워드)
    "대인관계력": (("말해 준 내 장점",), ("알려", "친절", "도와", "답해", "소통", "배려", "협력")),
    "자기동기력": (("말해 준 내 장점", "오늘의 첫 행동"), ("끝까지", "포기", "꾸준", "일찍", "책임감", "원인")),
}
PREFIX = {"자기조절력": "SR", "대인관계력": "IP", "자기동기력": "SM"}
MASK = "(이름 가림)"


def read_json(path, default=None):
    if not path.exists():
        if default is not None:
            return default
        sys.exit(f"입력 파일이 없습니다: {path}")
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        sys.exit(f"JSON 형식 오류: {path} ({e})")


def field(lines, name):
    for line in lines or []:
        key, _, value = line.partition(":")
        if key.strip() == name:
            return value.strip()
    return None


def cid(ability, date, text):
    return f"{PREFIX[ability]}-{date}-{hashlib.sha1(text.encode('utf-8')).hexdigest()[:6]}"


def build(inp):
    ritual = read_json(inp / "ritual-history.json")
    tasks = read_json(inp / "tasks.json")
    attendance = read_json(inp / "attendance.json", default={})
    approved = set(read_json(inp / "approved.json", default={"approved": []})["approved"])

    days = sorted(ritual.get("days", []), key=lambda d: d["date"])
    if not days:
        sys.exit("리추얼 기록에 days가 없습니다.")
    status = [(d["date"], field(d.get("close"), "강점 행동")) for d in days]
    closes = [s for _, s in status if s]
    weeks = sorted({datetime.date.fromisoformat(d["date"]).isocalendar()[:2] for d in days})
    late = sorted(d["date"] for d in days if field(d.get("open"), "표시") or field(d.get("close"), "표시"))

    # 자기조절력: '일부 실천했다·못 했다' 다음 기록일에 '실천했다'로 돌아온 날
    candidates, setbacks, rebounds = [], 0, 0
    for (d1, s1), (d2, s2) in zip(status, status[1:]):
        if s1 in ("일부 실천했다", "못 했다"):
            setbacks += 1
            if s2 == "실천했다":
                rebounds += 1
                plan = (field(next(x for x in days if x["date"] == d2)["open"], "오늘의 첫 행동") or "").replace(MASK, "").strip()
                text = f"{d1}에 '{s1}'로 마무리한 다음 기록일 {d2}에는 '실천했다'로 마무리했다."
                candidates.append({"ability": "자기조절력", "date": d2, "text": text,
                                   "evidence": f"리추얼 기록 {d1} 마무리 '강점 행동: {s1}' → {d2} 아침 '오늘의 첫 행동: {plan}' · 마무리 '강점 행동: 실천했다'"})
    for ability, (names, words) in ABILITIES.items():
        for d in days:
            for line in d.get("open") or []:
                key, _, value = line.partition(":")
                value = value.strip()
                if not any(n in key for n in names) or MASK in value or not any(w in value for w in words):
                    continue
                who = "동료" if "말해 준" in key else "나"
                text = f"동료가 '{value}'라고 적었다." if who == "동료" else f"아침 첫 행동으로 '{value}'(을)를 정했다."
                candidates.append({"ability": ability, "date": d["date"], "text": text,
                                   "evidence": f"리추얼 기록 {d['date']} 아침 '{key.strip()}'"})
    for c in candidates:
        c["id"] = cid(c["ability"], c["date"], c["text"])
        c["approved"] = c["id"] in approved
    candidates.sort(key=lambda c: (list(PREFIX).index(c["ability"]), c["date"], c["id"]))
    unknown = sorted(approved - {c["id"] for c in candidates})

    core = [t for t in tasks["tasks"] if t.get("core")]
    metrics = [
        {"label": "리추얼 기록 기간", "value": f"{days[0]['date']} ~ {days[-1]['date']}", "source": "리추얼 기록"},
        {"label": "기록이 있는 주", "value": f"{len(weeks)}주", "source": "리추얼 기록"},
        {"label": "아침 기록", "value": f"{sum(1 for d in days if d.get('open'))}일", "source": "리추얼 기록"},
        {"label": "마무리 기록", "value": f"{len(closes)}일", "source": "리추얼 기록"},
        {"label": "마무리 '실천했다'", "value": f"{closes.count('실천했다')}일 / {len(closes)}일 (일부 실천 {closes.count('일부 실천했다')} · 못 했다 {closes.count('못 했다')})", "source": "리추얼 기록"},
        {"label": "'일부 실천·못 했다' 다음 기록일에 '실천했다'", "value": f"{rebounds}번 / {setbacks}번", "source": "리추얼 기록", "story": "2026-09-29 → 09-30"},
        {"label": "나중에 쓴 기록(늦은 작성 표시)", "value": f"{len(late)}일", "source": "리추얼 기록"},
        {"label": "핵심 과제 마스터 승인", "value": f"{sum(1 for t in core if t['status'] == '마스터 승인')}개 / {len(core)}개", "source": "내 제출 현황"},
    ]
    if attendance.get("attended") is not None and attendance.get("total"):
        metrics.append({"label": "출석", "value": f"{attendance['attended']}일 / {attendance['total']}일", "source": "내 출석 기록"})
    return {"asOf": days[-1]["date"], "metrics": metrics, "candidates": candidates, "unknownApproved": unknown}


def sections_html(result):
    e = html.escape
    rows = "\n".join(
        f'      <tr><th scope="row">{e(m["label"])}</th><td>{e(m["value"])}</td><td>{e(m["source"])}'
        + (f' · 이야기 <a href="#d-0929">{e(m["story"])}</a>' if m.get("story") else "") + "</td></tr>"
        for m in result["metrics"])
    metrics = (f'<p class="asof">기준일 {e(result["asOf"])} · 자동 갱신 프로그램이 입력 파일에서 다시 집계한 값입니다.</p>\n'
               '    <table class="metrics">\n      <thead><tr><th>수치</th><th>값</th><th>출처</th></tr></thead>\n      <tbody>\n'
               f"{rows}\n      </tbody>\n    </table>")
    blocks = []
    for ability in PREFIX:
        items = [c for c in result["candidates"] if c["ability"] == ability and c["approved"]]
        lis = "\n".join(f'        <li><time>{e(c["date"])}</time> {e(c["text"])}<br><small>근거: {e(c["evidence"])}</small></li>' for c in items)
        blocks.append(f'    <div class="ability"><h3>{e(ability)}</h3>\n      <ul>\n{lis or "        <li>승인한 문장이 아직 없습니다.</li>"}\n      </ul></div>')
    return {"metrics": metrics, "abilities": "\n".join(blocks)}


def write(out, result):
    out.mkdir(parents=True, exist_ok=True)
    dump = lambda o: json.dumps(o, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    (out / "metrics.json").write_text(dump({"asOf": result["asOf"], "metrics": result["metrics"]}), encoding="utf-8", newline="\n")
    (out / "candidates.json").write_text(dump(result["candidates"]), encoding="utf-8", newline="\n")
    md = [f"# 능력별 문단 후보 (기준일 {result['asOf']})", "",
          "승인하려면 id를 inputs/approved.json의 approved 목록에 넣고 다시 실행합니다.", ""]
    for ability in PREFIX:
        md += [f"## {ability}", ""]
        md += [f"- [{'x' if c['approved'] else ' '}] `{c['id']}` {c['date']} {c['text']}  \n  근거: {c['evidence']}"
               for c in result["candidates"] if c["ability"] == ability]
        md.append("")
    if result["unknownApproved"]:
        md += ["## 경고: 후보에 없는 승인 id", ""] + [f"- `{i}`" for i in result["unknownApproved"]] + [""]
    (out / "candidates.md").write_text("\n".join(md), encoding="utf-8", newline="\n")
    s = sections_html(result)
    (out / "sections.html").write_text(f"{s['metrics']}\n\n{s['abilities']}\n", encoding="utf-8", newline="\n")
    return s


def apply(page, s):
    text = page.read_text(encoding="utf-8")
    for name, body in s.items():
        pat = re.compile(rf"(<!-- AUTO:{name}:start -->).*?(\s*<!-- AUTO:{name}:end -->)", re.S)
        if not pat.search(text):
            sys.exit(f"{page}에 AUTO:{name} 표시가 없습니다.")
        text = pat.sub(lambda m: f"{m.group(1)}\n    {body.lstrip()}{m.group(2)}", text)
    page.write_text(text, encoding="utf-8", newline="\n")


def tree_hash(folder):
    h = hashlib.sha256()
    for p in sorted(folder.rglob("*")):
        if p.is_file():
            h.update(p.relative_to(folder).as_posix().encode() + b"\0" + p.read_bytes())
    return h.hexdigest()


def main(argv):
    if len(argv) == 2 and argv[0] == "--selftest":
        hashes = []
        for _ in range(2):
            with tempfile.TemporaryDirectory() as tmp:
                write(pathlib.Path(tmp), build(pathlib.Path(argv[1])))
                hashes.append(tree_hash(pathlib.Path(tmp)))
        assert hashes[0] == hashes[1], f"결과가 다릅니다: {hashes}"
        print(f"selftest OK: 두 번 실행 결과가 같습니다 (sha256 {hashes[0]})")
        return
    if len(argv) not in (2, 4) or (len(argv) == 4 and argv[2] != "--apply"):
        sys.exit(__doc__)
    inp, out = pathlib.Path(argv[0]), pathlib.Path(argv[1])
    result = build(inp)
    s = write(out, result)
    print(f"출력: {out} (sha256 {tree_hash(out)})")
    print(f"후보 {len(result['candidates'])}개, 승인 {sum(c['approved'] for c in result['candidates'])}개")
    for i in result["unknownApproved"]:
        print(f"경고: 후보에 없는 승인 id {i}")
    if len(argv) == 4:
        apply(pathlib.Path(argv[3]), s)
        print(f"반영: {argv[3]}")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main(sys.argv[1:])
