BREADCRUMB: pex gitstate devin 20261109

## Verdict: DONE

## Evidence
- `python -B -m unittest discover -s gitstate/tests -t .` (run from pex/) ->
  exit 0; `Ran 9 tests in 10.247s` / `OK` (this run, second identical green run
  in 10.334s).
- `python -B gitstate/gitstate.py --help` -> exit 0.
- Tests spin up a temp repo under `gitstate/tmp_<rand>/` (git init -b work, one
  commit) and remove it in tearDown (`tests/test_gitstate.py:52-75`).
- Caller untouched: HEAD/branch/status/staged compared before vs after
  ensure_store + commit_state (`test_gitstate.py:77-83,99-114`).
- Commit counts: bootstrap+2 after snap_a+snap_b; bootstrap+1 when snap_a is
  committed twice -> `{commit:None,"unchanged":True}`, history stays 1 line
  (`test_gitstate.py:116-141`).
- show(rev) round-trips `normalize(snap_a)` (`test_gitstate.py:151-156`).
- store_dir inside repo working tree -> GitStateError, repo stays clean
  (`test_gitstate.py:102-107`; `gitstate.py:148-149`).
- Isolation: `-C` everywhere, 20s timeout, env strips GIT_DIR/GIT_WORK_TREE/
  GIT_INDEX_FILE/GIT_COMMON_DIR/GIT_OBJECT_DIRECTORY/GIT_CONFIG_*
  (`gitstate.py:60-97`); pre-write verify of toplevel/branch/common-dir/git-dir
  (`gitstate.py:114-124`); lock `store/.pex.lock` O_EXCL 30s stale
  (`gitstate.py:225-249`).
- No HTTP calls made; no 401/403/429 seen.

## Files
gitstate.py, tests/test_gitstate.py, tests/__init__.py, __init__.py,
README.md (30 lines), RESULT.json, RESULT.md.

rulecheck NOT_RUN (scripts/rulecheck/run.py absent in this checkout).
