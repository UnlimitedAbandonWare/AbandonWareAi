"""Rule-first signatures and opt-in, evidence-labelled LLM candidate rules."""
from collections import Counter, defaultdict
import json
import re
from .common import digest, read_json, write_json, write_text

HTTP_FAILURE_CODES = (401, 403, 429)

RULES = [
    ("ENC_PS51_PIPE", r"(?:powershell|ps5[.]?1).{0,100}(?:pipe|encoding|한글|깨짐)|pipe.{0,80}cp949"),
    ("WRAPPER_RELPATH_EXIT1", r"(?:wrapper|relative_to|relpath).{0,200}(?:exit|ValueError|relative)|tests? (?:passed|통과).{0,80}exit.?1"),
    ("ENC_WINDOWS_OUTPUT", r"Unicode(?:Encode|Decode)Error|codec can't (?:en|de)code|cp949|illegal multibyte"),
    ("LEASE_WAIT_HOLD", r"source-target-overlap|source-lease-(?:busy|scope)|lease.{0,100}(?:conflict|wait|hold)|owner-evidence-needed"),
    ("READY_FOCUS_SHADOW", r"DEFAULT_SHADOWED_BY_PROFILE|NOVA_READY.{0,20}(?:NOT_READY|BLOCKED)"),
    ("GLM_CONTEXT_FAIL", r"task.?delivery.?unavailable|SESSION_UNAVAILABLE|encrypted_content|deliveryMarker.{0,80}(?:absent|missing)"),
    ("SSE_CAPTURE_FAIL", r"(?:SSE|event.stream).{0,100}(?:truncat|missing|fail|empty.body|본문.{0,20}(?:누락|실패))|sse.?capture.?fail"),
    ("SYNTHETIC_DATA_PARTIAL", r"synthetic.{0,100}(?:partial|not.proven|fixture.only)|합성.{0,50}PARTIAL"),
    ("SKILL_BUDGET_OVERFLOW", r"skill.{0,100}(?:budget|overflow|omitt|누락)|context.{0,50}budget.{0,50}(?:exceed|over)"),
    ("ASK_LOGIN_UNDER_VIBE_OPEN", r"(?:VIBE_OPEN|PROTO_OPEN).{0,100}(?:login|admin|로그인)|DEFERRED_SECURITY"),
    ("CLI_CONTRACT_FAIL", r"unrecognized arguments?|invalid choice|expected one argument|unexpected keyword argument"),
    ("IO_PATH_FAIL", r"FileNotFoundError|No such file|cannot find (?:path|file)|can't open file|path-outside-root"),
    ("TOOL_TRANSPORT_FAIL", r"Browser is not available|HTTP.?400|tool.{0,80}(?:unavailable|not found)|MCP.{0,80}(?:failed|error)"),
    ("PROVIDER_AUTH_FAIL",
     r"\bHTTP(?:/[0-9]+(?:\.[0-9]+)?)?(?:[ \t]+(?:status(?:[ \t]+code)?|error))?"
     r"(?:[ \t]*[:=][ \t]*|[ \t]+)(?:401|403|429)\b(?!\.[0-9])"
     r"|\b(?:401|403|429)[ \t]+Client Error\b|missing.api.key|rate.limit|unauthorized"),
    ("BACKEND_UNAVAILABLE", r"backend_unavailable|ConnectionRefusedError|ECONNREFUSED"),
    ("VERIFICATION_FAIL", r"AssertionError|FAILED \(failures|BUILD FAILED|pytest.{0,40}failed|verificationExitCode.{0,8}[1-9]"),
    ("COMMAND_TIMEOUT", r"timed? out|TimeoutError|timeout.?expired"),
]
COMPILED = [(name, re.compile(pattern, re.I|re.S)) for name, pattern in RULES]
TYPE_PATTERN = r'LLM_[A-Z][A-Z0-9_]{2,27}'
EXCEPTION_TYPES = {
    "AssertionError":"VERIFICATION_FAIL", "FileNotFoundError":"IO_PATH_FAIL",
    "UnicodeEncodeError":"ENC_WINDOWS_OUTPUT", "UnicodeDecodeError":"ENC_WINDOWS_OUTPUT",
    "TimeoutError":"COMMAND_TIMEOUT", "ConnectionRefusedError":"BACKEND_UNAVAILABLE",
}


def failure_text(text):
    """Select active error fields and the terminal exception, excluding metadata."""
    try:
        data = json.loads(text)
    except (ValueError,TypeError):
        data = None
    if isinstance(data,dict):
        code = data.get("exitCode",data.get("exit_code"))
        status = str(data.get("status","")).lower()
        if data.get("isError") is not True and not (type(code) is int and code != 0) and (
                code == 0 or status in ("passed","pass","completed","success","ok")):
            return ""  # Successful nested results are not the failed boundary.
        for key in ("firstBlockingRule","reasonCode","reason"):
            reason = data.get(key)
            if (type(reason) is int and reason in HTTP_FAILURE_CODES
                    or isinstance(reason, str) and re.fullmatch(r"(?:http_)?(?:401|403|429)", reason, re.I)):
                return f"HTTP {str(reason)[-3:]}"
            if isinstance(reason,str) and re.fullmatch(r"[A-Za-z0-9_.:-]+",reason):
                # A controlled boundary code is authoritative even when unknown.
                # Explanatory output must not turn it into a different failure.
                return reason
        fields = ("firstBlockingRule","reasonCode","reason","error","message","stderr","output","stdout")
        selected = [data[key] for key in fields if key in data and data[key]]
        parts = [failure_text(value if isinstance(value,str) else json.dumps(value)) for value in selected]
        for key in ("httpStatus", "http_status"):
            value = data.get(key)
            if (type(value) is int or isinstance(value, str)) and str(value) in {"401", "403", "429"}:
                parts.append(f"HTTP {value}")
        text = "\n".join(parts)
    exceptions = re.findall(r"^[A-Za-z_][\w.]*(?:Error|Exception):[^\r\n]*",text,re.M)
    if exceptions:
        return exceptions[-1]
    return "\n".join(line for line in text.splitlines()
                     if not re.search(r"\b(?:passed|PASS|OK)\b",line,re.I)
                     or re.search(r"\b(?:failed|error|nonzero)\b|exit\D{0,3}[1-9]",line,re.I))


def classify(text):
    boundary = failure_text(text)
    exception = re.match(r"^([A-Za-z_][\w.]*):",boundary)
    if exception and exception[1].rsplit(".",1)[-1] in EXCEPTION_TYPES:
        return EXCEPTION_TYPES[exception[1].rsplit(".",1)[-1]]
    return next((name for name, pattern in COMPILED if pattern.search(boundary)), "UNCLASSIFIED")


def assist_unknown(rows, output, enabled=False, budget=500, propose=True):
    """Bounded candidate rules over public command/code signatures, never raw errors.

    The caller holds output_lock. Reserve attempts before outbound; promote valid
    pending rules only on a later invocation. LLM labels are not causal proof.
    """
    import os
    import sys
    output_failures = ('models-json','response-json','response-status','output-shape',
        'candidate-json','candidate-shape','candidate-id','candidate-type','empty-candidates')
    result = {'rows':rows, 'llm_calls':0, 'outbound_calls':0, 'unavailable':False, 'reason':'disabled',
              'projection':read_json(output/'cursor.json',{}).get('schema',0)}
    if not enabled:
        return result
    if type(budget) is not int or not 0 <= budget <= 500:
        raise ValueError('invalid-llm-budget')
    def signature(command, code):
        if (not isinstance(command,str) or not re.fullmatch(
                r'(?:python(?:3|\.exe)?|(?:powershell|pwsh)\.exe -> python(?:3|\.exe)?) scripts/[A-Za-z0-9_./-]+\.py', command)
                or '..' in command.split('/') or type(code) is not int or not 1 <= code <= 255):
            return None
        return digest(json.dumps([command,code]).encode())
    grouped = defaultdict(list)
    for row in rows:
        key = signature(row.get('command'),row.get('exit_code'))
        if row['type_id']=='UNCLASSIFIED' and key:
            grouped[key].append(row)
    state = read_json(output/'llm-state.json',{})
    if (not isinstance(state,dict) or any(not isinstance(state.get(name,{}),dict)
            for name in ('rules','pending')) or not isinstance(state.get('attempted',[]),list)):
        raise ValueError('invalid-llm-state')
    attempts = state.get('attempts',0)
    if type(attempts) is not int or not 0 <= attempts <= 500:
        raise ValueError('invalid-llm-counter')
    def valid_rules(name):
        valid = {}
        for key, rule in state.get(name,{}).items():
            if (isinstance(rule,dict) and isinstance(rule.get('type_id'),str)
                    and re.fullmatch(TYPE_PATTERN,rule['type_id'])
                    and signature(rule.get('command'),rule.get('exit_code'))==key):
                valid[key] = {field:rule[field] for field in ('command','exit_code','type_id')}
        return valid
    rules, pending = valid_rules('rules'), valid_rules('pending')
    rules.update({key:rule for key,rule in pending.items() if len(grouped.get(key,[]))>=2})
    state = {'attempts':attempts, 'attempted':[key for key in state.get('attempted',[])
            if isinstance(key,str) and re.fullmatch(r'[a-f0-9]{64}',key)],
            'rules':rules, 'pending':{}, 'disabled_reason':state.get('disabled_reason')
            if state.get('disabled_reason') in ('unauthorized','forbidden','rate_limited',
                'provider_failure','invalid_output','missing_model','budget_exhausted') else None,
            'output_failure':state.get('output_failure') if state.get('output_failure') in output_failures else None}
    result['output_failure'] = state['output_failure']
    mapped = []
    for row in rows:
        key = signature(row.get('command'),row.get('exit_code'))
        mapped.append({**row,'type_id':rules[key]['type_id'], 'base_type_id':'UNCLASSIFIED',
                       'classification_origin':'llm_candidate_rule'}
                      if row['type_id']=='UNCLASSIFIED' and key in rules else row)
    result['rows'] = mapped
    if rules:
        result['projection'] = str(result['projection'])+':'+digest(json.dumps(rules,sort_keys=True).encode())[:16]
    write_json(output/'llm-state.json',state)
    if not propose:
        result['reason'] = 'existing_rules'
        return result
    def unavailable(reason, http=None):
        result.update(unavailable=True,reason=reason,http_status=http)
        return result
    if state['disabled_reason']:
        return unavailable(state['disabled_reason'])
    candidates = [key for key,group in sorted(grouped.items()) if len(group)>=2
                  and key not in rules and key not in state['attempted']][:8]
    if not candidates:
        result['reason'] = 'no_new_signatures'
        return result
    if attempts >= budget:
        return unavailable('budget_exhausted')
    from apikit import common as api
    from apikit.providers import openai as provider
    if provider._paid_kill_switched():
        return unavailable('disabled')
    key_info = api.resolve_key(provider.SPEC['key_envs'],secrets={},
                               scopes={'Process':os.environ})
    if (not key_info['value'] or len(key_info['value'])<20 or re.search(
            r'dummy|changeme|replace[-_]?me|your[-_]?(?:api[-_]?)?key|^x+$',key_info['value'],re.I)):
        return unavailable('missing_key')
    headers = api.AUTH_STYLES['bearer'](key_info['value'])
    os.environ.setdefault('AWX_AGENT_SPEND_GUARD','1')
    state['attempted'] = sorted(set(state['attempted'])|set(candidates))
    def reserve():
        if state['attempts'] >= budget:
            state['disabled_reason'] = 'budget_exhausted'
            write_json(output/'llm-state.json',state)
            return False
        state['attempts'] += 1
        write_json(output/'llm-state.json',state)  # A crash never refunds an outbound attempt.
        result['outbound_calls'] += 1
        return True
    model, _ = provider._pick_model([])
    response = None
    if not model:
        if not reserve():
            return unavailable('budget_exhausted')
        response = api.http_request('GET','https://api.openai.com/v1/models',headers,timeout=10)
        if response.get('status')==200:
            try:
                model, _ = provider._pick_model([item['id'] for item in
                    json.loads(response.get('text') or '{}').get('data',[])
                    if isinstance(item,dict) and isinstance(item.get('id'),str)])
            except (ValueError,TypeError,AttributeError):
                state['disabled_reason'] = 'invalid_output'
                state['output_failure'] = result['output_failure'] = 'models-json'
                write_json(output/'llm-state.json',state)
                return unavailable('invalid_output',200)
    if model and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_./:-]{0,95}',model) and not model.startswith(('sk-','vck_')):
        if not reserve():
            return unavailable('budget_exhausted')
        public = [{'id':sig, 'command':grouped[sig][0]['command'],
                   'exit_code':grouped[sig][0]['exit_code']} for sig in candidates]
        request = {'model':model,'store':False,'max_output_tokens':384,
            'input':json.dumps({'instruction':'Return a JSON object with candidates: [{"id":"copied signature id","type_id":"LLM_SCRIPT_EXIT_FAILURE"}]. Copy each id exactly. Each type_id must fully match '+TYPE_PATTERN+' (7 to 32 characters total). Suggest category names for repeated command/exit signatures only. No explanations or causal/PASS claims.',
                              'signatures':public}), 'text':{'format':{'type':'json_object'}}}
        result['llm_calls'] = 1
        response = api.http_request('POST','https://api.openai.com/v1/responses',
            {**headers,'Content-Type':'application/json'},json.dumps(request).encode(),timeout=15)
        print('[AWX][api-spend] '+json.dumps({'provider':'openai','model':model,
            'purpose':'llm','why':'selfimprove_unknown_signature','caller':'scripts/selfimprove/classify.py',
            'httpStatus':response.get('status'),'attempt':state['attempts']}),file=sys.stderr)
    status = response.get('status') if response else None
    reason = {401:'unauthorized',403:'forbidden',429:'rate_limited'}.get(status,'provider_failure')
    if status==200 and result['llm_calls']:
        stage = 'response-json'
        try:
            body = json.loads(response.get('text') or '{}')
            stage = 'response-status'
            if body.get('status')!='completed':
                raise ValueError('incomplete')
            stage = 'output-shape'
            text = ''.join(part['text'] for item in body.get('output',[]) if item.get('type')=='message'
                           for part in item.get('content',[]) if part.get('type')=='output_text')
            stage = 'candidate-json'
            items = json.loads(text)['candidates']
            stage = 'candidate-shape'
            if not isinstance(items,list) or len(items)>len(candidates):
                raise ValueError('invalid-candidates')
            for item in items:
                stage = 'candidate-shape'
                sig, name = item['id'],item['type_id']
                stage = 'candidate-id'
                if sig not in candidates:
                    raise ValueError('invalid-id')
                stage = 'candidate-type'
                if not isinstance(name,str) or not re.fullmatch(TYPE_PATTERN,name):
                    raise ValueError('invalid-candidate')
                state['pending'][sig] = {**{k:grouped[sig][0][k] for k in ('command','exit_code')},'type_id':name}
            stage = 'empty-candidates'
            if not state['pending']:
                raise ValueError('empty-candidates')
            reason = 'candidates_pending'
        except (ValueError,KeyError,TypeError,AttributeError):
            state['pending'] = {}
            state['output_failure'] = result['output_failure'] = stage
            reason = 'invalid_output'
    elif status==200:
        reason = 'missing_model'
    if reason!='candidates_pending':
        state['disabled_reason'] = reason
    write_json(output/'llm-state.json',state)
    result.update(reason=reason,unavailable=reason!='candidates_pending',http_status=status)
    return result


def catalog(rows, output, llm_calls=0):
    grouped = defaultdict(list)
    for row in rows:
        grouped[row["type_id"]].append(row)
    types = []
    lines = ["# Failure catalog", "", "Only observed failing tool results; conversation claims excluded.", "",
             "| Type | Events | Sessions | First UTC | Last UTC | Source lines |", "|---|---:|---:|---|---|---|"]
    for kind, group in sorted(grouped.items(), key=lambda pair: (-len(pair[1]), pair[0])):
        times = sorted(row["ts"] for row in group)
        refs = list(dict.fromkeys(f'{r["source_file"]}:{r["line"]}' for r in group))[:3]
        item = {"type_id":kind,"count":len(group),"sessions":len({r["session"] for r in group}),
                "first":times[0],"last":times[-1],"sources":refs}
        types.append(item)
        lines.append(f'| {kind} | {len(group)} | {item["sessions"]} | {times[0]} | {times[-1]} | '+", ".join(refs)+" |")
    result = {"types":types,"events":len(rows),"llm_calls":llm_calls,"unknown":len(grouped["UNCLASSIFIED"])}
    write_json(output/"catalog.json", result)
    write_text(output/"CATALOG.md", "\n".join(lines)+"\n")
    return result
