// g2_atlas_coverage.cjs — G2 한글 비트맵 아틀라스 커버리지 점검 (devin-uaw-03, 2026-11-12)
// 지시서: main/resources/static/assets/g2-display/g2-hangul-atlas.js 가 실제 답에
// 자주 나오는 글자를 다 갖는지 재고 빠진 글자 목록을 만든다. 아틀라스는 텍스트
// 파싱만 한다(require/실행 없음 — 부작용 0). 출력은 data/eval/g2-atlas/coverage.json.
//
// 사용:
//   node scripts/g2_atlas_coverage.cjs            분석 + coverage.json 기록, 종료코드 = 게이트 판정
//   node scripts/g2_atlas_coverage.cjs --check    위와 동일 + stdout 요약
//   node scripts/g2_atlas_coverage.cjs --no-corpus  코퍼스 스캔 생략
//   --atlas <path> --out <path> --corpus-root <dir>(반복 가능) --top <n>
//
// 종료코드: 0 = 아틀라스가 자기 선언 커버리지(KSX1001 2350 + 자모51 + ASCII95) 100% 충족
//           1 = 선언 집합에 결손 있음 (분석·JSON 기록은 정상 수행)
//           2 = 도구 오류(파일 없음/파싱 실패/ICU 없음)
'use strict';
const fs = require('fs');
const path = require('path');
const crypto = require('crypto');

const ROOT = path.resolve(__dirname, '..');
const DEFAULT_ATLAS = 'main/resources/static/assets/g2-display/g2-hangul-atlas.js';
const DEFAULT_OUT = 'data/eval/g2-atlas/coverage.json';
const DEFAULT_CORPUS_ROOTS = ['data/chat-sessions', 'data/eval/g2-proofread', 'data/eval/g2-paging'];
const CORPUS_EXTS = new Set(['.txt', '.log', '.json', '.jsonl', '.md']);
const CORPUS_MAX_FILE = 2 * 1024 * 1024;
const CORPUS_MAX_TOTAL = 8 * 1024 * 1024;
const CORPUS_MAX_AGE_DAYS = 45;

function parseArgs(argv) {
    const a = { check: false, corpus: true, atlas: DEFAULT_ATLAS, out: DEFAULT_OUT, corpusRoots: [], top: 50 };
    for (let i = 2; i < argv.length; i++) {
        const t = argv[i];
        if (t === '--check') a.check = true;
        else if (t === '--no-corpus') a.corpus = false;
        else if (t === '--atlas') a.atlas = argv[++i];
        else if (t === '--out') a.out = argv[++i];
        else if (t === '--corpus-root') a.corpusRoots.push(argv[++i]);
        else if (t === '--top') a.top = parseInt(argv[++i], 10);
        else { console.error('unknown arg: ' + t); process.exit(2); }
    }
    if (!a.corpusRoots.length) a.corpusRoots = DEFAULT_CORPUS_ROOTS.slice();
    if (!Number.isFinite(a.top) || a.top < 1) a.top = 50;
    return a;
}

// --- D1: 아틀라스 글자 집합 추출(파일 텍스트 파싱, 실행 없음) -------------------
function loadAtlasCps(atlasPath) {
    const text = fs.readFileSync(atlasPath, 'utf8');
    const m = text.match(/cps:\[([0-9xXa-fA-F,\s]+)\]/);
    if (!m) throw new Error('atlas-parse-failed: cps array not found');
    const cps = m[1].split(',').map(s => parseInt(s.trim(), 16)).filter(n => Number.isFinite(n));
    const head = k => { const r = text.match(new RegExp(k + ':(0x[0-9a-fA-F]+|\\d+)')); return r ? Number(r[1]) : null; };
    return {
        cps, declaredCount: head('count'), firstCp: head('firstCp'), lastCp: head('lastCp'),
        sha256: crypto.createHash('sha256').update(text, 'utf8').digest('hex'),
        sizeBytes: Buffer.byteLength(text, 'utf8'),
    };
}

// --- D2: 기준 집합 -------------------------------------------------------------
// KS X 1001 완성형 2,350자 = EUC-KR 행 B0A1..C8FE (25행 x 94). WHATWG euc-kr
// 디코더가 정확한 유니코드 매핑을 준다(full ICU 필요, Node 기본 포함).
function ksx1001Set() {
    let dec;
    try { dec = new TextDecoder('euc-kr'); } catch (e) { throw new Error('icu-missing: euc-kr decoder unavailable'); }
    const set = [];
    for (let hi = 0xB0; hi <= 0xC8; hi++) {
        for (let lo = 0xA1; lo <= 0xFE; lo++) {
            const ch = dec.decode(new Uint8Array([hi, lo]));
            if (ch && ch !== '�') set.push(ch.codePointAt(0));
        }
    }
    return set;
}
const range = (a, b) => { const r = []; for (let c = a; c <= b; c++) r.push(c); return r; };

// 자주 쓰는 기호: 지시서 예시(· … % ℃) + 아틀라스 포함 21종 + 한국어 답변 빈출
// (± × ÷ ￦ ₩ ℉ ㎡ 화살표 원형숫자 별표 따옴표류 전각괄호 등). 목록은 JSON에 풀코드로 남긴다.
function symbolSet(atlasExtras) {
    const curated = [
        0x00B7, 0x2026, 0x0025, 0x2103, 0x203B, 0x00B1, 0x00D7, 0x00F7, 0x2109, 0x33A1,
        0xFFE5, 0x20A9, 0x2013, 0x2014, 0x2018, 0x2019, 0x201C, 0x201D, 0x2032, 0x2033,
        0x3001, 0x3002, 0x3008, 0x3009, 0x300A, 0x300B, 0x3010, 0x3011, 0x30FB,
        0xFF01, 0xFF1F, 0xFF08, 0xFF09, 0xFF5E, 0xFF06, 0xFF0A, 0xFF0B, 0xFF0C,
        0xFF0D, 0xFF0E, 0xFF0F, 0xFF1A, 0xFF1B, 0xFF1D, 0xFF20, 0xFF3B, 0xFF3D,
        0xFF3F, 0xFF40, 0xFF5B, 0xFF5D, 0xFFE3,
        0x2190, 0x2191, 0x2192, 0x2193, 0x2194, 0x2605, 0x2606, 0x25CB, 0x25CF,
        0x25A0, 0x25A1, 0x25B6, 0x25B7, 0x25C0, 0x25C1, 0x2665, 0x2661, 0x260E,
        0x2460, 0x2461, 0x2462, 0x2463, 0x2464, 0x2465, 0x2466, 0x2467, 0x2468, 0x2469,
        0x321C, 0x3297, 0xFF04,
    ];
    return [...new Set(curated.concat(atlasExtras))];
}

// 코퍼스: 최근 답 로그에서 상위 글자 (있으면). 바인드: 확장자/크기/나이 제한.
function corpusSet(roots, topN) {
    const freq = new Map();
    let files = 0, bytes = 0;
    const cutoff = Date.now() - CORPUS_MAX_AGE_DAYS * 864e5;
    const scan = p => {
        let st; try { st = fs.statSync(p); } catch { return; }
        if (st.isDirectory()) {
            let ents; try { ents = fs.readdirSync(p, { withFileTypes: true }); } catch { return; }
            for (const e of ents) { if (bytes >= CORPUS_MAX_TOTAL) return; scan(path.join(p, e.name)); }
        } else if (CORPUS_EXTS.has(path.extname(p).toLowerCase()) &&
                   st.size <= CORPUS_MAX_FILE && st.mtimeMs >= cutoff && bytes < CORPUS_MAX_TOTAL) {
            let t; try { t = fs.readFileSync(p, 'utf8'); } catch { return; }
            files++; bytes += st.size;
            for (const ch of t) {
                const cp = ch.codePointAt(0);
                if (cp < 0x21 || (cp >= 0x7F && cp <= 0xA0)) continue; // 공백·제어문자 제외
                freq.set(cp, (freq.get(cp) || 0) + 1);
            }
        }
    };
    for (const r of roots) scan(path.join(ROOT, r));
    const sorted = [...freq.entries()].sort((a, b) => b[1] - a[1] || a[0] - b[0]);
    return { freq, sorted, files, bytes, top: sorted.slice(0, topN) };
}

// --- D3: 비교 + 리포트 ----------------------------------------------------------
function compare(name, refCps, atlasSet, topN, freqMap) {
    const missing = refCps.filter(cp => !atlasSet.has(cp));
    const order = cp => freqMap && freqMap.has(cp) ? -(freqMap.get(cp)) : 0;
    const missSorted = missing.slice().sort((a, b) => (order(a) - order(b)) || a - b);
    return {
        total: refCps.length, covered: refCps.length - missing.length, missing: missing.length,
        coveragePct: refCps.length ? +(100 * (refCps.length - missing.length) / refCps.length).toFixed(2) : null,
        missingTop: missSorted.slice(0, topN).map(cp => ({
            cp, hex: 'U+' + cp.toString(16).toUpperCase().padStart(4, '0'),
            ch: String.fromCodePoint(cp), freq: freqMap && freqMap.get(cp) || undefined,
        })),
    };
}

function main() {
    const a = parseArgs(process.argv);
    const atlasPath = path.join(ROOT, a.atlas);
    if (!fs.existsSync(atlasPath)) { console.error('atlas missing: ' + a.atlas); process.exit(2); }
    let atlas;
    try { atlas = loadAtlasCps(atlasPath); } catch (e) { console.error(e.message); process.exit(2); }
    const atlasSet = new Set(atlas.cps);

    // 아틀라스 내 비한글(기준집합 밖) 글자 = 생성기가 의도한 '기호 21' 등을 집계한다.
    const atlasNonHangul = atlas.cps.filter(c => c < 0xAC00 || c > 0xD7A3);
    const atlasNonKsxExtra = atlasNonHangul.filter(c => !(c >= 0x20 && c <= 0x7E) && !(c >= 0x3131 && c <= 0x3163));

    let ksx; try { ksx = ksx1001Set(); } catch (e) { console.error(e.message); process.exit(2); }
    const ksxSet = new Set(ksx);
    const corpus = a.corpus ? corpusSet(a.corpusRoots, 300) : { freq: new Map(), sorted: [], files: 0, bytes: 0, top: [] };

    const declared = { // 생성기가 선언한 커버리지 — 게이트 대상
        ksx1001: compare('ksx1001', ksx, atlasSet, a.top),
        hangulJamoModern51: compare('hangulJamoModern51', range(0x3131, 0x3163), atlasSet, a.top),
        asciiPrintable95: compare('asciiPrintable95', range(0x20, 0x7E), atlasSet, a.top),
    };
    const informational = { // 실사용 관점 참고 집합 — 게이트 제외, 격차는 리포트에 남긴다
        hangulSyllablesAll11172: compare('hangulSyllablesAll11172', range(0xAC00, 0xD7A3), atlasSet, a.top),
        commonSymbols: compare('commonSymbols', symbolSet(atlasNonKsxExtra), atlasSet, a.top),
        corpusTop: corpus.sorted.length
            ? compare('corpusTop', corpus.top.map(([cp]) => cp), atlasSet, a.top, corpus.freq)
            : { skipped: 'no recent corpus files under ' + a.corpusRoots.join(', ') },
        corpusAll: corpus.sorted.length
            ? compare('corpusAll', corpus.sorted.map(([cp]) => cp), atlasSet, a.top, corpus.freq)
            : { skipped: 'no recent corpus files under ' + a.corpusRoots.join(', ') },
    };
    const atlasExtrasBeyondKsx = atlas.cps.filter(c => c >= 0xAC00 && c <= 0xD7A3 && !ksxSet.has(c));

    const gateFails = Object.entries(declared).filter(([, v]) => v.missing > 0).map(([k]) => k);
    const report = {
        schema: 'awx.g2-atlas-coverage.v1',
        generatedAt: new Date().toISOString(),
        tool: 'scripts/g2_atlas_coverage.cjs', lane: 'devin-uaw-03',
        atlas: {
            path: a.atlas, sha256: atlas.sha256, sizeBytes: atlas.sizeBytes,
            declaredCount: atlas.declaredCount, parsedCps: atlas.cps.length,
            firstCp: atlas.firstCp, lastCp: atlas.lastCp,
            hangulCps: atlas.cps.length - atlasNonHangul.length,
            nonHangulCps: atlasNonHangul.length,
            hangulBeyondKsx1001: atlasExtrasBeyondKsx.length,
        },
        corpus: { roots: a.corpusRoots, files: corpus.files, bytes: corpus.bytes, distinctChars: corpus.sorted.length },
        declared, informational, gate: { sets: Object.keys(declared), failed: gateFails },
        verdict: gateFails.length ? 'DECLARED-COVERAGE-INCOMPLETE' : 'DECLARED-COVERAGE-OK',
    };

    const outPath = path.join(ROOT, a.out);
    fs.mkdirSync(path.dirname(outPath), { recursive: true });
    fs.writeFileSync(outPath, JSON.stringify(report, null, 2) + '\n', 'utf8');

    if (a.check) {
        const line = (n, v) => v.skipped
            ? `${n}: SKIPPED (${v.skipped})`
            : `${n}: ${v.covered}/${v.total} = ${v.coveragePct}% missing=${v.missing}` +
              (v.missing ? ' top=' + v.missingTop.slice(0, 12).map(m => m.ch + '(' + m.hex + ')').join(' ') : '');
        console.log('[g2-atlas] atlas ' + atlas.cps.length + ' glyphs (declared ' + atlas.declaredCount + '), hangul ' + report.atlas.hangulCps + ', nonHangul ' + report.atlas.nonHangulCps);
        for (const [k, v] of Object.entries(declared)) console.log('  GATE ' + line(k, v));
        for (const [k, v] of Object.entries(informational)) console.log('  info ' + line(k, v));
        console.log('[g2-atlas] corpus files=' + corpus.files + ' bytes=' + corpus.bytes + ' distinct=' + corpus.sorted.length);
        console.log('[g2-atlas] verdict=' + report.verdict + ' gateFails=' + (gateFails.join(',') || 'none') + ' -> ' + a.out);
    }
    process.exit(gateFails.length ? 1 : 0);
}
main();
