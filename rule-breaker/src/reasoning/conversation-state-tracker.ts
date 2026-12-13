import type { LineageOverrideInput } from './semantic-lineage-verifier';
import { KoreanVoiceNormalizer, type VoiceRepair } from './korean-voice-normalizer';

export type TrackedSlotKey =
  | 'language'
  | 'sentenceLimit'
  | 'region'
  | 'port'
  | 'runtime'
  | 'retrievalMode'
  | 'modelPreference';

export interface ConversationTurnLike {
  question: string;
  answer?: string;
  review?: string;
}

export interface SlotState {
  key: TrackedSlotKey;
  labelKo: string;
  activeValue: string;
  supersededValues: string[];
  updatedAtTurn: number;
}

export interface ConversationStateSnapshot {
  schemaVersion: 'rb.conversation-state.v1';
  activeSlots: Partial<Record<TrackedSlotKey, SlotState>>;
  explicitConstraints: string[];
  lineageOverrides: LineageOverrideInput[];
  activeSummaryKo: string;
  promptDirectiveKo: string;
}

const SLOT_LABELS_KO: Record<TrackedSlotKey, string> = {
  language: '언어',
  sentenceLimit: '분량',
  region: '지역',
  port: '포트',
  runtime: '런타임',
  retrievalMode: '검색방식',
  modelPreference: '모델선호',
};

const CARRY_TAG_RE = /\[누적 유지 조건:\s*([^\]]+)\]/g;
const CARRY_KEY_MAP: Record<string, TrackedSlotKey> = {
  언어: 'language',
  language: 'language',
  분량: 'sentenceLimit',
  sentenceLimit: 'sentenceLimit',
  지역: 'region',
  region: 'region',
  포트: 'port',
  port: 'port',
  런타임: 'runtime',
  runtime: 'runtime',
  검색: 'retrievalMode',
  검색방식: 'retrievalMode',
  retrievalMode: 'retrievalMode',
  모델선호: 'modelPreference',
  modelPreference: 'modelPreference',
};

const NEGATED_SUFFIX_RE = /^\s*(?:말고|아니(?:고|라)?|쓰지\s*(?:말|마)|사용하지\s*(?:말|마)|하지\s*(?:말|마)|제외|금지)/i;

function isNegatedAfter(text: string, endIndex: number): boolean {
  return NEGATED_SUFFIX_RE.test(text.slice(endIndex, endIndex + 16));
}

export class ConversationStateTracker {
  extractState(
    history: readonly ConversationTurnLike[] = [],
    currentQuestion = '',
    voiceRepairs: readonly VoiceRepair[] = [],
  ): ConversationStateSnapshot {
    const slots = new Map<TrackedSlotKey, SlotState>();
    const explicitConstraints: string[] = [];

    const updateSlot = (key: TrackedSlotKey, value: string, turnIdx: number, supersededHint?: string): void => {
      const trimmed = value.trim();
      if (!trimmed) return;
      const existing = slots.get(key);
      const superseded = existing ? [...existing.supersededValues] : [];
      if (supersededHint && supersededHint.trim() && supersededHint.trim() !== trimmed && !superseded.includes(supersededHint.trim())) {
        superseded.push(supersededHint.trim());
      }
      if (existing && existing.activeValue !== trimmed) {
        if (!superseded.includes(existing.activeValue)) {
          superseded.push(existing.activeValue);
        }
      }
      const filteredSuperseded = superseded.filter((v) => v !== trimmed);
      slots.set(key, {
        key,
        labelKo: SLOT_LABELS_KO[key],
        activeValue: trimmed,
        supersededValues: filteredSuperseded,
        updatedAtTurn: turnIdx,
      });
    };

    const parseCarryTag = (reviewText: string | undefined, turnIdx: number): void => {
      if (!reviewText) return;
      for (const match of reviewText.matchAll(CARRY_TAG_RE)) {
        const pairs = match[1].split(',');
        for (const pair of pairs) {
          const eq = pair.indexOf('=');
          if (eq <= 0) continue;
          const rawKey = pair.slice(0, eq).trim();
          const rawVal = pair.slice(eq + 1).trim();
          const mapped = CARRY_KEY_MAP[rawKey];
          if (mapped && rawVal) {
            updateSlot(mapped, rawVal, turnIdx);
          }
        }
      }
    };

    const scanUtterance = (rawUtterance: string, turnIdx: number, extraRepairs: readonly VoiceRepair[] = []): void => {
      if (!rawUtterance || !rawUtterance.trim()) return;
      const norm = KoreanVoiceNormalizer.normalize(rawUtterance);
      const text = norm.repairedText || norm.normalizedText || rawUtterance;

      // Apply voice / inline self-repairs first so superseded values are explicitly recorded
      for (const rep of [...norm.repairs, ...extraRepairs]) {
        const sup = rep.superseded.trim();
        const act = rep.active.trim();
        const actPort = act.match(/^(?:포트\s*)?(\d{2,5})(?:\s*번\s*포트)?$/)?.[1];
        const supPort = sup.match(/^(?:포트\s*)?(\d{2,5})(?:\s*번\s*포트)?$/)?.[1];
        if (actPort) {
          updateSlot('port', actPort, turnIdx, supPort);
        } else if (/^GraphRAG$/i.test(act) || /^RAG$/i.test(act)) {
          updateSlot('retrievalMode', /^GraphRAG$/i.test(act) ? 'GraphRAG' : 'RAG', turnIdx, sup);
        } else if (/^(?:Java\s*17|자바\s*17|Python|파이썬|Node\.?js|노드|TypeScript|타입스크립트|PowerShell|파워셸|Go|Golang|Rust|러스트|Kotlin|코틀린)$/i.test(act)) {
          const canonRuntime = (v: string) => /java|자바/i.test(v) ? 'Java 17'
            : /python|파이썬/i.test(v) ? 'Python'
            : /typescript|타입스크립트/i.test(v) ? 'TypeScript'
            : /powershell|파워셸/i.test(v) ? 'PowerShell'
            : /\bgo(?:lang)?\b/i.test(v) ? 'Go'
            : /rust|러스트/i.test(v) ? 'Rust'
            : /kotlin|코틀린/i.test(v) ? 'Kotlin'
            : /node|노드/i.test(v) ? 'Node.js'
            : v;
          updateSlot('runtime', canonRuntime(act), turnIdx, canonRuntime(sup));
        }
      }

      // Language mentions in utterance order
      const langHits: { pos: number; val: string }[] = [];
      for (const m of text.matchAll(/(?:한국어|한글|\bkorean\b)(?:로|으로)?/gi)) {
        if (m.index !== undefined && !isNegatedAfter(text, m.index + m[0].length)) {
          langHits.push({ pos: m.index, val: '한글' });
        }
      }
      for (const m of text.matchAll(/(?:영어|영문|\benglish\b)(?:로|으로)?/gi)) {
        if (m.index !== undefined && !isNegatedAfter(text, m.index + m[0].length)) {
          langHits.push({ pos: m.index, val: '영어' });
        }
      }
      langHits.sort((a, b) => a.pos - b.pos);
      for (const hit of langHits) updateSlot('language', hit.val, turnIdx);

      // Sentence / line length constraints
      for (const m of text.matchAll(/(\d{1,2})\s*(문장|줄)(?:\s*(?:이내|이하|으로|로))?/g)) {
        if (m.index !== undefined && !isNegatedAfter(text, m.index + m[0].length)) {
          updateSlot('sentenceLimit', `${m[1]}${m[2]}`, turnIdx);
        }
      }

      // Port mentions in utterance order
      for (const m of text.matchAll(/포트\s*(\d{2,5})|(\d{4,5})\s*번\s*포트/g)) {
        const portVal = m[1] || m[2];
        if (portVal && m.index !== undefined && !isNegatedAfter(text, m.index + m[0].length)) {
          updateSlot('port', portVal, turnIdx);
        }
      }

      // Region mentions in utterance order
      const regionPatterns: readonly [RegExp, string][] = [
        [/서울(?:로|으로|기준|리전)?/g, '서울'],
        [/부산(?:으로|로|기준|리전)?/g, '부산'],
        [/도쿄(?:로|으로|기준|리전)?/g, '도쿄'],
        [/(?:버지니아|\bus-east-1\b)/gi, 'us-east-1'],
      ];
      const regionHits: { pos: number; val: string }[] = [];
      for (const [pat, label] of regionPatterns) {
        for (const m of text.matchAll(pat)) {
          if (m.index !== undefined && !isNegatedAfter(text, m.index + m[0].length)) {
            regionHits.push({ pos: m.index, val: label });
          }
        }
      }
      regionHits.sort((a, b) => a.pos - b.pos);
      for (const hit of regionHits) updateSlot('region', hit.val, turnIdx);

      // Runtime / framework mentions (skip proposals explicitly presented for correction/ pushback)
      const isPushbackContext = /(?:새로\s*띄우려|도입하려)[\s\S]{0,60}(?:교정|검토|반례|문제)/.test(text);
      const runtimePatterns: readonly [RegExp, string][] = [
        [/(?:자바|java)\s*17/gi, 'Java 17'],
        [/파이썬|\bpython\b/gi, 'Python'],
        [/타입스크립트|\btypescript\b/gi, 'TypeScript'],
        [/파워셸|\bpowershell\b/gi, 'PowerShell'],
        [/노드|\bnode\.?js\b/gi, 'Node.js'],
        [/\bgolang\b/gi, 'Go'],
        [/러스트|\brust\b/gi, 'Rust'],
        [/코틀린|\bkotlin\b/gi, 'Kotlin'],
      ];
      const runtimeHits: { pos: number; val: string }[] = [];
      if (!isPushbackContext) {
        for (const [pat, label] of runtimePatterns) {
          for (const m of text.matchAll(pat)) {
            if (m.index !== undefined && !isNegatedAfter(text, m.index + m[0].length)) {
              runtimeHits.push({ pos: m.index, val: label });
            }
          }
        }
      }
      runtimeHits.sort((a, b) => a.pos - b.pos);
      for (const hit of runtimeHits) updateSlot('runtime', hit.val, turnIdx);

      // Retrieval mode mentions
      const retrievalHits: { pos: number; val: string }[] = [];
      for (const m of text.matchAll(/\bGraphRAG\b|그래프\s*래그/gi)) {
        if (m.index !== undefined && !isNegatedAfter(text, m.index + m[0].length)) {
          retrievalHits.push({ pos: m.index, val: 'GraphRAG' });
        }
      }
      for (const m of text.matchAll(/\bRAG\b/g)) {
        if (m.index !== undefined && !isNegatedAfter(text, m.index + m[0].length)) {
          retrievalHits.push({ pos: m.index, val: 'RAG' });
        }
      }
      retrievalHits.sort((a, b) => a.pos - b.pos);
      for (const hit of retrievalHits) updateSlot('retrievalMode', hit.val, turnIdx);
    };

    history.forEach((turn, idx) => {
      parseCarryTag(turn?.review, idx + 1);
      if (turn?.question) scanUtterance(turn.question, idx + 1);
    });
    if (currentQuestion) {
      scanUtterance(currentQuestion, history.length + 1, voiceRepairs);
    }

    const activeSlots: Partial<Record<TrackedSlotKey, SlotState>> = {};
    const lineageOverrides: LineageOverrideInput[] = [];
    const summaryPairs: string[] = [];
    const directiveLines: string[] = [];

    for (const key of Object.keys(SLOT_LABELS_KO) as TrackedSlotKey[]) {
      const slot = slots.get(key);
      if (!slot) continue;
      activeSlots[key] = slot;
      explicitConstraints.push(`${slot.labelKo}: ${slot.activeValue}`);
      summaryPairs.push(`${slot.labelKo}=${slot.activeValue}`);
      if (slot.supersededValues.length > 0) {
        lineageOverrides.push({
          key: slot.key,
          activeValue: slot.activeValue,
          supersededValues: [...slot.supersededValues],
          mandatory: true,
          turnIndex: slot.updatedAtTurn,
        });
        directiveLines.push(
          `- [필수 최신 정정] ${slot.labelKo}: 반드시 "${slot.activeValue}" 기준으로 답하세요 (이전 값 "${slot.supersededValues.join(', ')}"은 취소됨 — 절대 회귀 금지)`,
        );
      } else {
        directiveLines.push(`- [유지 제약] ${slot.labelKo}: "${slot.activeValue}"`);
      }
    }

    return {
      schemaVersion: 'rb.conversation-state.v1',
      activeSlots,
      explicitConstraints,
      lineageOverrides,
      activeSummaryKo: summaryPairs.join(', '),
      promptDirectiveKo: directiveLines.join('\n'),
    };
  }
}

export function extractConversationState(
  history: readonly ConversationTurnLike[] = [],
  currentQuestion = '',
  voiceRepairs: readonly VoiceRepair[] = [],
): ConversationStateSnapshot {
  return new ConversationStateTracker().extractState(history, currentQuestion, voiceRepairs);
}
