"""읽기 전용 공개 후보 감사. 상세 결과는 Git 제외 runtime 안에만 쓴다.

비밀값/파일 내용은 결과에 복사하지 않는다. 패턴 검사로 공개 안전을 보증하지 않는다.
Git index/이력/원본 파일을 수정하거나 네트워크에 접속하지 않는다.
"""
import argparse
from collections import Counter,defaultdict
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess

ROOT=Path(__file__).resolve().parents[1]
PATTERNS={
    'provider_key':rb'\b(?:sk-(?:proj-)?[A-Za-z0-9_-]{24,}|gh[pousr]_[A-Za-z0-9]{30,}|AIza[A-Za-z0-9_-]{30,}|hf_[A-Za-z0-9]{25,}|GOCSPX-[A-Za-z0-9_-]{20,})\b',
    'private_key':rb'-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----',
    'database_password_url':rb'\b(?:postgres(?:ql)?|mysql|mongodb)://[^\s:/]{1,100}:[^\s/@]{1,200}@',
}


def git(*args: str,input_data: bytes | None = None) -> bytes:
    return subprocess.run(['git',*args],cwd=ROOT,input=input_data,stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE,check=True).stdout


def secret_kinds(data: bytes,known: list[bytes]) -> list[str]:
    """검출 종류만 반환한다. 일치 문자열이나 원문은 외부로 내보내지 않는다."""
    kinds=[name for name,pattern in PATTERNS.items() if re.search(pattern,data)]
    if any(value in data for value in known):kinds.append('matches_local_credential')
    return kinds


def local_credentials() -> list[bytes]:
    values=[]
    env=ROOT/'.env'
    if env.is_file():
        for line in env.read_text(encoding='utf-8-sig').splitlines():
            key,sep,value=line.partition('=')
            if sep and not key.lstrip().startswith('#') and any(x in key.upper() for x in ('KEY','TOKEN','PASSWORD','SECRET')):
                value=value.strip().strip('\"\'')
                if len(value)>10:values.append(value.encode())
    def visit(item):
        if isinstance(item,dict):
            for key,value in item.items():
                if isinstance(value,str) and len(value)>10 and any(x in key.lower() for x in ('secret','token','private_key')):
                    values.append(value.encode())
                visit(value)
        elif isinstance(item,list):
            for value in item:visit(value)
    for name in ('credentials.json','google_calendar_token.json'):
        path=ROOT/name
        if path.is_file():visit(json.loads(path.read_text(encoding='utf-8-sig')))
    return values


def names(data: bytes) -> set[str]:
    return {x for x in data.decode('utf8').split('\0') if x}


def run(output: Path,history: bool) -> dict:
    output=output.resolve()
    if not output.is_relative_to(ROOT/'proactive_v1/runtime'):
        raise ValueError('audit output must stay in proactive_v1/runtime')
    output.mkdir(parents=True,exist_ok=True)
    tracked=names(git('ls-files','-z'))
    candidates=tracked | names(git('ls-files','--others','--exclude-standard','-z'))
    rows=[];skipped=[]
    for base,dirs,files in os.walk(ROOT,followlinks=False):
        for name in list(dirs):
            p=Path(base)/name
            if p.is_symlink() or p.is_junction():
                skipped.append(p.relative_to(ROOT).as_posix());dirs.remove(name)
        for name in files:
            p=Path(base)/name;rel=p.relative_to(ROOT).as_posix()
            # 자신의 산출물을 다시 세어 감사할 때마다 용량이 늘어나는 집계를 피한다.
            if p.is_relative_to(output):continue
            if p.is_symlink():skipped.append(rel);continue
            rows.append(dict(path=rel,bytes=p.stat().st_size,tracked=rel in tracked,candidate=rel in candidates))
    ignored=names(git('ls-files','--others','--ignored','--exclude-standard','-z'))
    tracked_ignored=names(git('ls-files','--cached','--ignored','--exclude-standard','-z'))
    groups=defaultdict(lambda:dict(files=0,bytes=0));duplicates=defaultdict(list);findings=[];review=[]
    source_text={p:(ROOT/p).read_text(encoding='utf-8-sig') for p in candidates if p.endswith('.py') and (ROOT/p).is_file()}
    known=local_credentials()
    for row in rows:
        p=row['path'];path=ROOT/p;parts=Path(p).parts
        group=parts[0] if len(parts)>1 else '(root)';groups[group]['files']+=1;groups[group]['bytes']+=row['bytes']
        if p.startswith('.git/') or p in ignored or p in tracked_ignored:
            row.update(category='B',reason='Git metadata or ignored local data/cache/environment')
        elif p.endswith('.md') and p.startswith(('docs/superpowers/','experiments/')):
            row.update(category='C',reason='Historical protocol/design; retain and review relevance')
        else:row.update(category='A',reason='Public source, configuration, test, documentation or licensed asset')
        if row['candidate']:
            data=path.read_bytes();hits=secret_kinds(data,known)
            if hits:findings.append(dict(path=p,kinds=hits))
            if p in source_text:
                duplicates[hashlib.sha256(data).hexdigest()].append(p)
        # 원본 보고서·옛 실험·백업은 삭제 후보가 아니라 검토 목록으로 기록한다.
        needs_review=(p.endswith('.md') and (len(parts)==1 and p!='README.md' or p.startswith('docs/superpowers/')
                      or 'REPORT' in path.name)) or '/before/' in p or p.endswith(('.bak','.backup'))
        if p in source_text and p.startswith('experiments/'):
            needs_review=True
        if needs_review:
            stem=path.stem
            refs=sorted(q for q,text in source_text.items() if q!=p and stem in text)
            review.append(dict(path=p,bytes=row['bytes'],candidate=row['candidate'],
                static_name_references=refs,reference_limit='name match only; dynamic/CLI references may be missed',
                recommendation='Preserve; review overlapping historical material or local-data dependency before any removal'))
    history_result=None
    if history:
        object_rows=git('rev-list','--objects','--all').decode().splitlines()
        paths={r.split(' ',1)[0]:r.split(' ',1)[1] for r in object_rows if ' ' in r}
        info=git('cat-file','--batch-check=%(objectname) %(objecttype) %(objectsize)',input_data=('\n'.join(paths)+'\n').encode()).decode().splitlines()
        blobs=[line.split()[0] for line in info if line.split()[1]=='blob']
        raw=git('cat-file','--batch',input_data=('\n'.join(blobs)+'\n').encode());pos=0;hits=[]
        for oid in blobs:
            end=raw.index(b'\n',pos);header=raw[pos:end].split();size=int(header[2]);pos=end+1
            content=raw[pos:pos+size];pos+=size+1
            found=secret_kinds(content,known)
            if found:hits.append(dict(blob=oid,path=paths[oid],kinds=found))
        history_result=dict(commits=int(git('rev-list','--count','--all')),blobs=len(blobs),findings=hits,
            scope='all reachable refs; excludes dangling objects/reflogs/remote-only history')
    summary=dict(files=len(rows),bytes=sum(r['bytes'] for r in rows),folders=dict(groups),
        categories=dict(Counter(r['category'] for r in rows)),moved_files=0,
        candidates=len(candidates),candidate_bytes=sum(r['bytes'] for r in rows if r['candidate']),
        candidate_large=[r for r in rows if r['candidate'] and r['bytes']>5*1024**2],
        largest_files=sorted(rows,key=lambda r:-r['bytes'])[:40],tracked_ignored=sorted(tracked_ignored),
        secret_findings=findings,history=history_result,exact_duplicate_python=[v for v in duplicates.values() if len(v)>1],
        skipped_links=skipped,excluded_audit_output=str(output.relative_to(ROOT)),
        limitations=['Pattern/exact-local-secret scan is not a guarantee against all credentials or personal information.',
                    'No image/audio biometric inspection or legal redistribution approval is performed.'])
    def save(name,value):
        (output/name).write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
    save('summary.json',summary);save('review-candidates.json',review)
    (output/'inventory.jsonl').write_text(''.join(json.dumps(r,ensure_ascii=False)+'\n' for r in rows),encoding='utf8')
    (output/'public-files.txt').write_text('\n'.join(sorted(candidates))+'\n',encoding='utf8')
    return summary


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,default=ROOT/'proactive_v1/runtime/publication-audit')
    parser.add_argument('--history',action='store_true')
    args=parser.parse_args();result=run(args.output,args.history)
    print(json.dumps({k:result[k] for k in ('files','bytes','categories','candidates','candidate_bytes','tracked_ignored','secret_findings')},ensure_ascii=False,indent=2))
