import subprocess,json,os,re,sys,tempfile,glob
R=r"C:\AbandonWare\demo-1\demo-1\src"
asks=["재개할 가치 있어? 세션 상태 보고 판단해줘",
"코덱스한테 소스 수정 지시서 써줘",
"lease 막혀서 멈췄는데 이어서 해",
"두 번째 인스턴스 18190 띄워서 검증해",
"임베딩 모델 바꿔서 shadow 인덱스로 비교",
"BM25랑 dense 하이브리드 RRF 성능 측정",
"Neo4j 그래프 RAG 1~2홉 확장",
"서버 재시작해서 반영해",
"회귀 테스트 돌려서 확인",
"프로세스 너무 많아 정리해",
"3090 GPU 나갔는데 API로 돌려",
"첨부 HOLD 지연 30초 넘게 걸려",
"웹검색 Brave 안 쓰여",
"관리자 로그인 필요하대"]
idx=open(os.path.join(R,".agents","skills-intent-index.yaml"),encoding="utf-8").read()
indexed=set(re.findall(r"\b(demo1-[a-z0-9\-]+|[a-z]+-[a-z0-9\-]+)\b",idx))
allsk={os.path.basename(os.path.dirname(p)) for p in glob.glob(os.path.join(R,".agents","skills","*","SKILL.md"))}
print("skills",len(allsk),"in index",len(allsk&indexed),"not indexed",len(allsk-indexed))
for a in asks:
    fd,tp=tempfile.mkstemp(suffix=".txt"); os.write(fd,a.encode("utf-8")); os.close(fd)
    r=subprocess.run([sys.executable,"-B","scripts/demo1_vibe_skill_router.py","resolve","--text-file",tp],cwd=R,capture_output=True)
    os.remove(tp)
    try: j=json.loads(r.stdout.decode("utf-8","replace"))
    except Exception: print("ERR",a,r.stdout[:200],r.stderr[:200]); continue
    print(f"{a[:28]:<30} -> {j.get('primary')} | opt={j.get('optional')} | {j.get('via','')}{' soft' if j.get('soft') else ''}")
print("NOT_INDEXED_SAMPLE",sorted(allsk-indexed)[:60])
