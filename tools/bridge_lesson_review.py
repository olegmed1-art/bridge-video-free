"""Pinned post-processing adapter for linked board and sequence review packages."""
from collections import defaultdict
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile, ZIP_DEFLATED, ZipInfo
import json
import os
import re
import subprocess

from bridge_contracts.lesson_play import (
    SEATS, check, field, near, pbn, run_attempt, validate_auction_prefix,
)

VERSION = "0.4.0"


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      allow_nan=False, separators=(",", ":")).encode()


def digest(data):
    return sha256(data).hexdigest()


def read_packet(path, pin):
    data = Path(path).read_bytes()
    check(digest(data) == pin, "input_sha256")
    import io
    with ZipFile(io.BytesIO(data)) as z:
        check(len(set(z.namelist())) == len(z.infolist())
              and sum(i.file_size for i in z.infolist()) < 512*1024**2, "unsafe_zip")
        return {k:z.read(k) for k in z.namelist()}


def clock(t):
    return f"{t//3600000:02}:{t//60000%60:02}:{t//1000%60:02}.{t%1000:03}"


def audio(sp):
    flags = [[round(a*1000),round(b*1000),kind] for a,b,kind in sp["review"]]
    flags.extend(sp.get("gaps_ms",[]))
    lines = sp["segments"]
    ids = set()
    prev = -1
    for x in lines:
        a,b = x["start"],x["end"]
        check(0 <= a < b and a>=prev and x["index"] not in ids, "asr_time_or_duplicate")
        ids.add(x["index"])
        prev = a
        if not x["text"].strip() or x.get("unintelligible"):
            flags.append([a,b,"speech_unclear"])
    tasks = []
    for a,b,kind in sorted(flags):
        check(0 <= a < b, "gap_range")
        retry = kind in {"speech_unclear","CHECK_CUT","speech_disputed"}
        tasks.append(dict(interval_ms=[a,b],reason=kind,
                          retry_window_ms=[max(0,a-500),min(b+500,a+11500)] if retry else None,
                          action="local_retry_candidate" if retry else "check_signal_only"))
    return lines,sorted(flags),tasks


def retry_local(source, job, tasks):
    """One finite, explicitly selected excerpt. Local files only. No audio repair."""
    which = job["task"]
    check(type(which) is int and 0 <= which < len(tasks), "retry_index")
    window = tasks[which]["retry_window_ms"]
    check(window and 0 < window[1]-window[0] <= 12000, "not_retryable")
    a,b = window
    check(not any(t["retry_window_ms"] is None and t["interval_ms"][0]<b
                  and t["interval_ms"][1]>a for t in tasks), "gap_overlap")
    media = Path(job["media"]).resolve(strict=True)
    model = Path(job["model"]).resolve(strict=True)
    import hashlib
    with media.open("rb") as f:
        check(hashlib.file_digest(f,"sha256").hexdigest()==source["sha"], "media_drift")
    with (model/"model.bin").open("rb") as f:
        check(hashlib.file_digest(f,"sha256").hexdigest()==job["model_sha256"], "model_drift")
    with TemporaryDirectory() as tmp:
        wav = Path(tmp)/"sample.wav"
        subprocess.run(["ffmpeg","-nostdin","-v","error","-xerror","-ss",str(a/1000),
                        "-protocol_whitelist","file","-i",str(media),"-t",str((b-a)/1000),
                        "-vn","-ac","1","-ar","16000","-af","atempo=0.85",str(wav)],
                       timeout=60,check=True)
        from faster_whisper import WhisperModel
        engine = WhisperModel(str(model),device="cpu",cpu_threads=2,local_files_only=True)
        segments,_ = engine.transcribe(str(wav),language="ru",beam_size=8,
                                        condition_on_previous_text=False,vad_filter=False)
        return dict(status="candidate_only",tempo=0.85,beam=8,window_ms=window,
                    model=job["model_sha256"],wav_sha256=digest(wav.read_bytes()),
                    text=" ".join(x.text.strip() for x in segments))


def candidates(page, lines, flags):
    previous = {}
    seen = set()
    out = []
    for snap in page["table_snapshots"]:
        a,b = snap["first"][0],snap["last"][0]
        now = dict(snap["table"])
        check(page["start_frame"][0]<=a<=b<=page["last_frame"][0], "board_time")
        if now == previous and out and a-out[-1]["last"][0]<=1000:
            out[-1]["last"] = snap["last"]
            continue
        overlap = set(now.items()) & set(previous.items())
        change = "candidate"
        if overlap and (len(now)<len(previous) or len(overlap)<len(previous)):
            change = "possible_undo_or_occlusion"
        elif (set(now.items())-overlap) & seen:
            change = "possible_replay_or_duplicate"
        added=sorted(set(now.items())-overlap)
        removed=sorted(set(previous.items())-overlap)
        neighbor=out[-1]["last"] if out else None
        seen.update(now.items())
        previous = now
        out.append(dict(first=snap["first"],last=snap["last"],table=now,status=change,
                        speech=near(lines,a,b+1,flags),order_confirmed=False,
                        neighbor_before=neighbor,appeared=added,disappeared=removed))
    return out


def load_inputs(job):
    base = read_packet(job["linked"],job["linked_sha256"])
    manifest = json.loads(base["manifest.json"])
    check(all(digest(base[k])==v for k,v in manifest.items()),"linked_manifest")
    board,sp,idx = [json.loads(base[k]) for k in ("boards.json","speech-index.json","evidence.json")]
    source = board["source"]
    check(source==sp["source"]==job["source"] and board["version"]==job["version"]
          and re.fullmatch("[A-Za-z0-9_-]+",source["id"]) and source["rev"]
          and re.fullmatch("[0-9a-f]{64}",source["sha"]), "source_revision")
    media = {k:v for k,v in base.items() if re.fullmatch(r"proof/\d+\.jpg", k)}
    sequence = dict(observations=[],frames={},boundaries_ms={},unclosed_leads={})
    if job.get("sequence"):
        seq = read_packet(job["sequence"],job["sequence_sha256"])
        for line in seq["checksums.sha256"].decode().splitlines():
            h,k=line.split("  ",1)
            check(digest(seq[k])==h, "sequence_manifest")
        sequence = json.loads(seq["sequence.json"])
        check(sequence["source"]==source and sequence["drive_version"]==job["version"]
              and sequence["package_sha256"]==job["linked_sha256"]
              and sequence["speech_sha256"]==sp["audio"], "cross_revision")
        for t,f in sequence["frames"].items():
            k=f["file"]
            check(k in ("table/"+t+".jpg","screen/"+t+".jpg") and
                  digest(seq[k])==f["sha256"] and f["pts"]==clock(int(t)),"frame_binding")
            if f.get("index_ref"):
                check(idx[t]==f["index_ref"],"index_ref")
            media[k]=seq[k]
    for p in board["pages"]:
        refs = [p["start_frame"],p["last_frame"],*p["position"]["frames"],*p["auction_frames"]]
        refs += [x[k] for x in p["table_snapshots"] for k in ("first","last")]
        check(all(idx[str(t)][0]==h for t,h in refs), "index_drift")
    return board,sp,sequence,media


def refine(action, samples):
    """Narrow observation brackets only within a single increasing center."""
    left=action["plays"][0]["played"]["source"][0]
    lead=action["plays"][0]["played"]["source"][1]
    full=action["plays"][0]["played"]["source"][2]
    verified={x["seat"]:x["played"]["value"] for x in action["plays"]}
    last={}
    for snap in samples:
        ts=snap["first"][0]
        if not lead <= ts <= full:
            continue
        now=snap["table"]
        if not now or any(verified.get(s)!=v for s,v in now.items()):
            continue
        if any(now.get(s)!=v for s,v in last.items()):
            continue
        last=now
        for p in action["plays"]:
            if p["seat"] in now:
                p.setdefault("first_index_match",snap["first"])
    upper=full
    for play in reversed(action["plays"]):
        high=play.get("first_index_match",[full])[0]
        upper=min(upper,high)
        play["seen_by_ms"]=lead if play["order"]==1 else upper
        play["click_time_ms"]=None
        # Public plays prior to this move are logical order, not assumed
        # screen visibility. Keep video observation time separate.
        play["time_basis"]="bounded_by_later_card_or_center"


def assemble(job):
    board,sp,seq,media = load_inputs(job)
    source = board["source"]
    frames = {int(t) for t,v in seq["frames"].items() if v["file"].startswith("table/")}
    lines,flags,tasks = audio(sp)
    groups = defaultdict(list)
    reader = None
    if job.get("layout")=="reference-1500x888":
        from tools.lesson_table_reader import TableReader
        profile=Path(job["profile"]).read_bytes()
        check(digest(profile)==job["profile_sha256"] and
              seq["sample_crop_xyxy"]==[0,74,1500,962],"profile_binding")
        reader=TableReader(profile,seq["bank_sha256"])
    for row in seq["observations"]:
        key = row["attempt"]
        check(key in job["attempts"],"unmapped_attempt")
        meta=job["attempts"][key]
        # Legacy v03 panels are external visual observations, never automatic OCR.
        row.update(panel_checked=False,counter_checked=False)
        if meta.get("panel_review") == job["sequence_sha256"]:
            row.update(panel_checked=True,counter_checked=True,verification="external_visual_review")
        if reader:
            codes=reader.read(media["table/%d.jpg"%row["full_ms"]])
            for play in row["plays"]:
                found=[v for v in codes.get(play["seat"],[]) if v!="??"]
                play["reread"]=found
                if any(any(a!=b and a!="?" and b!="?" for a,b in zip(play["card"],v))
                       for v in found):
                    row["panel_checked"]=False
        if not groups[key] or row!=groups[key][-1]:
            groups[key].append(row)
    items,skills,issues = [],[],[]
    prev=-1
    ids=set()
    for page in board["pages"]:
        number = page["board"]
        lo,hi=page["start_frame"][0],page["last_frame"][0]
        check(number not in ids and prev<lo<hi,"board_identity_or_overlap")
        prev=hi
        ids.add(number)
        lines_here=[s for s in lines if lo<=s["start"] and s["end"]<=hi]
        lead=page["lead"]
        item=dict(board=number,range_ms=[lo,hi],position=page["position"],auction=page["auction"],
                  auction_frames=page["auction_frames"],cells=page.get("cells"),
                  cell_source=page.get("cell_source"),lead=field(
                      {k:lead.get(k) for k in ("seat","observed_play","interval","visible_before")},
                      [lead.get("before_frame"),lead.get("after_frame")],"input_observation"),
                  potential_resets=page["possible_resets"],attempts=[],
                  auction_speech=near(lines_here,page["auction_frames"][0][0],page["auction_frames"][-1][0],flags),
                  lead_speech=near(lines_here,*lead.get("interval",[lo,lo]),flags),
                  candidates=candidates(page,lines_here,flags),issues=[],status="partial_visual")
        items.append(item)
        try:
            hand=page["position"]
            check(not hand.get("derived"),"derived_input_needs_visual_confirmation")
            item["pbn"]=pbn(hand["hands"])
            auction=validate_auction_prefix(page["auction"]["normalized_calls"],dealer=page["dealer"])
            check(auction["contract"] and auction==page["auction"],"auction_prefix_or_conflict")
            for key,rows in groups.items():
                meta=job["attempts"][key]
                if meta["board"]!=number:
                    continue
                pinned = seq.get("hands_and_auction",{}).get(str(number))
                if pinned:
                    check(all(page[k]==v for k,v in pinned.items()),"board_drift")
                meta=dict(meta,rollback=seq["boundaries_ms"].get(key+"_rollback",[]))
                if meta.get("claim"):
                    claim=dict(meta["claim"])
                    claim["panel_reviewed"]=bool(meta.get("panel_review")==job.get("sequence_sha256")
                        and all(seq["frames"].get(str(claim.get(k)),{}).get("file","").startswith("table/")
                                for k in ("accepted_ms","scoreboard_ms")))
                    meta["claim"]=claim
                attempt=run_attempt(page,key,rows,meta,frames,lines_here,flags)
                for action in attempt["actions"]:
                    refine(action,item["candidates"])
                item["attempts"].append(attempt)
                for issue in attempt["issues"]:
                    issues.append(dict(board=number,attempt=key,**issue))
                if attempt["actions"]:
                    skills.append(dict(board=number,attempt=key,source_ms=attempt["actions"][-1]["previous_panel_ms"],
                        skill="Проверить число доступных взяток перед выбором следующего хода",
                        condition="Известны контракт, стороны счётчика и текущая попытка",
                        counterexample="После возврата нельзя прибавлять взятки предыдущей попытки",
                        status="teacher_review",canonical_promotion_allowed=False))
            if not item["attempts"]:
                item["issues"].append("no_reviewed_line")
            elif (len(item["attempts"])==1 and item["attempts"][0]["continuous"]
                  and item["attempts"][0]["kind"]["value"]=="first"
                  and not page["possible_resets"]
                  and not any(k.startswith(str(number)) and not k[len(str(number)):len(str(number))+1].isdigit()
                              for k in seq["boundaries_ms"])
                  and not any(k in seq.get("unclosed_leads",{}) for k in groups
                              if job["attempts"][k]["board"]==number)
                  and not any(x["status"].startswith("possible_") for x in item["candidates"])):
                item["status"]="linked_review_ready"
        except (ValueError,KeyError,TypeError,IndexError) as exc:
            item["issues"].append(str(exc))
        issues.extend(dict(board=number,reason=r,interval=[lo,hi]) for r in item["issues"])
    check(all(job["attempts"][k]["board"] in ids for k in groups),"unknown_board")
    links=[]
    for link in job.get("links",[]):
        try:
            item = next(b for b in items if b["board"]==link["board"])
            attempt = next(a for a in item["attempts"] if a["attempt"]==link["attempt"])
            trick = next(t for t in attempt["actions"] if t["trick"]==link["trick"])
            play = next(p for p in trick["plays"] if p["seat"]==link["seat"])
            line = next(s for s in lines if s["index"]==link["segment"])
            check(item["range_ms"][0]<=line["start"]<line["end"]<=item["range_ms"][1],
                  "cross_board_link")
            a,b=play["observation_window_ms"]
        except (StopIteration,ValueError,KeyError):
            issues.append(dict(reason="unbound_comment",reference=link))
            continue
        relation="before" if line["end"]<=a else "after" if line["start"]>=b else "uncertain"
        crossed=bool(attempt["rollback"] and line["end"]>=attempt["rollback"][1])
        noisy=any(l<line["end"] and r>line["start"] for l,r,_ in flags)
        links.append(dict(reference=link,phrase_ms=[line["start"],line["end"]],timing=relation,
                          cross_return=crossed,usable_as_fact=False,
                          status="speech_review" if noisy else "review_candidate"))
    status="audio_only" if not items else ("linked_review_ready" if all(
        b["status"]=="linked_review_ready" for b in items) else "partial_visual")
    result=dict(version=VERSION,source=source,drive_version=job["version"],status=status,
                video="https://drive.google.com/file/d/"+source["id"]+"/view",
                canonical_promotion_allowed=False,production_ready=False,boards=items,
                speech_status="review" if flags else "indexed_only",audio_coverage_verified=False,
                boundaries=seq["boundaries_ms"],unclosed_leads=seq.get("unclosed_leads",{}),
                evidence=seq["frames"],speech=lines,speech_review=tasks,issues=issues,
                source_hashes={k:v for k,v in job.items() if k.endswith("_sha256")},
                skills_for_review=skills,comment_links=links)
    if status=="linked_review_ready" and (not lines or flags or issues):
        result["status"]="partial_visual"
        result["issues"].append(dict(reason="speech_alignment_review"))
    if job.get("retry"):
        result["retry"]=retry_local(source,job["retry"],tasks)
    if "decision_review" in job:
        from bridge_contracts.lesson_decisions import build
        result["decision_graph"] = build(result, job)
    return result,media

def render(result):
    school=["# Сверка урока", "", "Версия "+VERSION+" • "+result["status"],
            "Полнота речи отдельно требует проверки. Автоматическое утверждение запрещено.",""]
    student=["# Задания для разбора", "", "Черновик для проверки преподавателем.", ""]
    for b in result["boards"]:
        n=b["board"]
        url="https://drive.google.com/file/d/"+result["source"]["id"]+"/view?t="
        t=b["range_ms"][0]
        a=b["auction"]
        school += [f"## Сдача {n} · [{clock(t)}]({url}{t//1000}s)",
                   f"{a.get('contract')} {a.get('declarer')} · {b['status']}",
                   " ".join(a["normalized_calls"]),b.get("pbn","Расклад требует проверки."),
                   " ".join(b["issues"])]
        student += [f"## Сдача {n} · {clock(t)}",
                    "Проследите торговлю. Кто ходит первым и какие карты уже известны?",
                    " ".join(a["normalized_calls"]) if not b["issues"] else "Нужна сверка источника.",""]
        for x in b["attempts"]:
            school += ["", "### "+x["attempt"]+" · "+str(x["kind"]["value"]),""]
            for y in x["actions"]:
                t=y["previous_panel_ms"]
                line=" → ".join(p["seat"]+" "+p["played"]["value"] for p in y["plays"])
                school.append(f"- [{clock(t)}]({url}{t//1000}s) №{y['trick']} {line} · {y['winner']} · {y['ns_ew']}")
            bound=x["possible_declarer_tricks"]["value"]
            if bound:
                school.append(f"\nГраницы до возврата или окончания {bound['min']}–{bound['max']}.")
                if bound["impossible"]:
                    school.append("Контракт уже невозможно выполнить.")
            val=x["actual_tricks"]["value"]
            school.append("Итог неизвестен." if val is None else f"Взято {val}.")
            if x["rollback"]:
                school.append("Возврат между "+" и ".join(map(clock,x["rollback"][:2]))+".")
            school.append("")
    school += ["","## Реплики для проверки",""]
    for entry in result["comment_links"]:
        link=entry["reference"]
        s=next(x for x in result["speech"] if x["index"]==link["segment"])
        school.append(f"- {link['attempt']} №{link['trick']} · {clock(s['start'])} · {link['basis']} · {entry['status']}")
    school += ["","## Что сверить",""]
    for issue in result["issues"]:
        school.append("- "+str(issue.get("board",""))+" "+issue.get("attempt","")+" · "+
                      issue["reason"]+" "+"–".join(map(clock,issue.get("interval",[]))))
    display=[(s["start"],1,f"[{clock(s['start'])}–{clock(s['end'])}] #{s['index']} {s['text']}")
             for s in result["speech"]]
    for q in result["speech_review"]:
        a,b=q["interval_ms"]
        label={"speech_unclear":"речь не разобрана","GAP_10S":"нет надёжной привязки речи",
               "CHECK_CUT":"сверить стык","damaged_audio":"пропуск, повреждён звук"}.get(q["reason"],q["reason"])
        display.append((a,0,f"[{clock(a)}–{clock(b)} — {label}]"))
    return {"index.md":"\n".join(school).encode(),"student.md":"\n".join(student).encode(),
            "speech.txt":"\n".join(x[-1] for x in sorted(display)).encode(),
            "school.json":encode(result),"skills-review.json":encode(result["skills_for_review"]),
            "checks.json":encode(dict(issues=result["issues"],speech=result["speech_review"],
                                      visual=result["status"],production_ready=False))}


def verify(path,run):
    with ZipFile(path) as z:
        m=json.loads(z.read("manifest.json"))
        check(m["run"]==run and len(z.namelist())==len(m["files"])+1 and
              all(digest(z.read(k))==v for k,v in m["files"].items()),"output_drift")
        return m["status"]


def publish(job_path,root):
    job=json.loads(job_path.read_bytes())
    code=[digest(Path(p).read_bytes()) for p in (
        __file__,Path(__file__).with_name("lesson_table_reader.py"),
        *[Path(__file__).resolve().parents[1]/p for p in ("bridge_contracts/lesson_play.py",
          "dds_training/playline.py","bridge_contracts/video_auction.py","bridge_contracts/video_deal.py",
          "tools/bridge_video_positions.py")])]
    if "decision_review" in job:
        code.append(digest((Path(__file__).resolve().parents[1] /
                            "bridge_contracts/lesson_decisions.py").read_bytes()))
    run=digest(encode([VERSION,code,job]))
    root.mkdir(mode=0o700,parents=True,exist_ok=True)
    out=root/(run+".zip")
    if not out.exists():
        # Content-addressed checkpoint, independent of transient output paths.
        cp=root/(run+".checkpoint")
        with TemporaryDirectory(dir=root) as tmp:
            work=Path(tmp)
            if cp.exists():
                # Recheck input pins before trusting prior media or observations.
                *_,media=load_inputs(job)
                saved=json.loads(cp.read_bytes())
                check(saved["run"]==run and digest(encode(saved["result"]))==saved["sha"],"checkpoint_drift")
                result=saved["result"]
            else:
                result,media=assemble(job)
                if not cp.exists():
                    staged=work/"checked"
                    staged.write_bytes(encode(dict(run=run,result=result,sha=digest(encode(result)))))
                    try:
                        os.link(staged,cp)
                    except FileExistsError:
                        check(staged.read_bytes()==cp.read_bytes(),"checkpoint_race")
            data={**media,**render(result)}
            if "decision_graph" in result:
                data["decision-graph.json"] = encode(result["decision_graph"])
            data["review-map.json"]=encode({k:v for k,v in job.items() if k in {
                "version","source","attempts","layout","links","decision_review","linked_sha256",
                "sequence_sha256","profile_sha256"}})
            data["code-fingerprints.json"]=encode(code)
            data["manifest.json"]=encode(dict(run=run,status=result["status"],
                                             files={k:digest(v) for k,v in data.items()}))
            staged=work/"result"
            with ZipFile(staged,"x") as z:
                for k,v in sorted(data.items()):
                    z.writestr(ZipInfo(k),v,compress_type=ZIP_DEFLATED,compresslevel=3)
            verify(staged,run)
            try:
                os.link(staged,out)
            except FileExistsError:
                check(digest(staged.read_bytes())==digest(out.read_bytes()),"concurrent_output")
    return dict(status=verify(out,run),sha256=digest(out.read_bytes()),path=str(out))
