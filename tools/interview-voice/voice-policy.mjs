export const TTS_MODEL = 'gemini-3.8-flash-lite-tts';
const STANDARD_RATE_FROM = Date.parse('2027-01-01T00:00:00+09:00');

export function ttsPolicy(now) {
  // Rates are public paid-tier quotes. Google applies the configured project's tier.
  const priceUsdPerMillion = now < STANDARD_RATE_FROM ? { input: 0.5, output: 6 } : { input: 1, output: 12 };
  return { model: TTS_MODEL, billing: 'google-project', priceUsdPerMillion };
}

export function usesVoiceCore({ topic, concise, speak }) {
  return concise && speak && (topic === 'interview' || topic === 'bicycle');
}

const segmenter = new Intl.Segmenter('ko', { granularity: 'sentence' });

export function spokenSentences(text) {
  const sentences = [];
  let chars = 0;
  for (const { segment } of segmenter.segment(text)) {
    const sentence = segment.trim();
    if (!/[.!?。！？]$/u.test(sentence) || /[\[\]{}<>#*]|https?:|www\.|(?:출처|인용|추론|미리보기)\s*[:：]|^(?:검색|생성|처리|분석)\s*중(?:입니다|(?=$|[\s.!?。！？]))/iu.test(sentence)) break;
    if (sentence.length > 110 || chars + sentence.length > 200 || sentences.length === 2) break;
    sentences.push(sentence);
    chars += sentence.length;
  }
  return sentences;
}
