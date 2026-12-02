"""Portable bounded source-intent classifier; no files, network or prompt logs."""
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'scripts'))
from demo1_vibe_skill_router import local_environment_intake

CONTEXT = (
    'triggerReason=source-edit-intent; Use $demo1-source-edit-three-way-preflight. '
    'Source writes require NEUTRAL_QUERY=APPLY and the source-owner guard. '
    'Record via $demo1-work-ledger.'
)
BROWSER_CONTEXT = (
    ' '
    'SOURCE_BROWSER: Unless the user opts out, open or reuse the affected localhost page before writing. Use the Desktop Browser or connected Chrome. Default to http://127.0.0.1:18180/chat. Record the page or blocker and recheck the affected flow after edits.'
)
EDIT_ACTION = r'(?:fix|patch|update|edit|modify|change|refactor|add|remove)'


def docs_or_tests_request(prompt):
    subject = r'(?:chat\s+(?:(?:page|ui)\s+)?(?:layout\s+)?)?(?:docs?|documentation|tests?)\b'
    english = rf'(?i)^\s*(?:please\s+)?{EDIT_ACTION}\s+(?:the\s+)?{subject}'
    follow_up = rf'(?i)(?:[.!?;]\s+|\b(?:and|then)\s+)(?:please\s+)?{EDIT_ACTION}\b'
    korean = r'(?:문서|테스트)만\s*(?:수정|고쳐|변경|패치)'
    return bool(re.search(korean, prompt) or (re.search(english, prompt) and not re.search(follow_up, prompt)))


def source_edit_intent(prompt):
    if not isinstance(prompt,str) or not prompt.strip():return False
    if local_environment_intake(prompt):
        return False
    mutation=r'(?i)(\bimplement\b|\bmodify\b|\bpatch\b|\bfix\b|\bedit\b|\badd\b|\bremove\b|\brefactor\b|\bupdate\b|\bchange\b|구현|수정|패치|고쳐|변경|추가|제거|리팩터)'
    root=r'(?<![A-Za-z0-9_.\\/:-])(?:main[\\/]java[\\/]|main[\\/]resources[\\/]|app[\\/]src[\\/]main[\\/]java_clean[\\/]|app[\\/]src[\\/]main[\\/]resources[\\/])'
    source=r'(?i)(\bapplication[ -]?source\b|\bsource[ -]?code\b|\bbackend(?:[ -]?implementation)?\b|소스[ ]?코드|애플리케이션[ ]?소스)'
    chat_ui = (
        r'(?i)(\b(?:fix|patch|update|edit|modify|change|refactor)\s+(?:the\s+)?chat\s+(?:page|ui|layout)\b'
        r'|채팅\s*(?:화면|ui|레이아웃)(?:을|를)?\s*(?:수정|고쳐|변경|패치|리팩터))'
    )
    read_only=r'(?i)(read[ -]?only|do not edit|do not modify|without editing|analysis only|analy[sz]e only|review only|audit only|plan only|수정\s?하지\s?마|편집\s?하지\s?마|분석\s?만|검토\s?만|계획\s?만|write[ -]?only)'
    sequence=r'(?is)\bthen\b.{0,120}\b(?:please\s+)?(?:implement|modify|patch|fix|edit|add|remove|refactor|update|change)\b.{0,160}'+root
    explicit_source = re.search(mutation, prompt) and (re.search(root, prompt, re.I) or re.search(source, prompt))
    if not (explicit_source or (re.search(chat_ui, prompt) and not docs_or_tests_request(prompt))):
        return False
    restrictions=list(re.finditer(read_only,prompt))
    return not restrictions or any(m.start()>=restrictions[-1].end() for m in re.finditer(sequence,prompt))


def main():
    try:
        raw=sys.stdin.buffer.read(65537)
        if len(raw)>65536:return 0
        event=json.loads(raw.decode('utf-8-sig'))
        prompt = event.get('prompt')
        triggered=source_edit_intent(prompt)
        if '--classify' in sys.argv:sys.stdout.write('true' if triggered else 'false')
        elif triggered:
            context = CONTEXT if docs_or_tests_request(prompt) else CONTEXT + BROWSER_CONTEXT
            if '--context-only' in sys.argv:
                sys.stdout.write(context)
                return 0
            result=json.dumps({'hookSpecificOutput':{'hookEventName':'UserPromptSubmit','additionalContext':context}},separators=(',',':'))
            if len(result.encode())<=1024:sys.stdout.write(result)
    except (ValueError,TypeError,AttributeError):pass
    return 0


if __name__=='__main__':raise SystemExit(main())
