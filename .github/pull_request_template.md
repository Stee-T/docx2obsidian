# docx2obsidian: Pull Request checklist

The postprocess pass order is essential and proven on a large corpus. Before requesting review, confirm (same gates, same order, as `.github/workflows/ci.yml`):

- [ ] `python3 -m ruff check .` clean
- [ ] `python3 -m py_compile preprocess_docx.py postprocess.py config.py inspect_docx.py convert_all.py testfixtures/gen/run_fixtures.py testfixtures/gen/gen_fixtures.py`
- [ ] `python3 -m pytest tests -q --cov=preprocess_docx --cov=postprocess --cov=config --cov=convert_all --cov=inspect_docx --cov-fail-under=70` green
- [ ] `python3 -m pytest tests -q -m idempotence` green
- [ ] `python3 testfixtures/gen/run_fixtures.py` → 26/26 rc=0, designed stderr only
- [ ] If you touched `postprocess.py` `main()`: pass order unchanged, or every reorder justified in the PR description with gate evidence
- [ ] If your change is corpus-visible (maintainers): full-corpus diff fully attributed to your rule
- [ ] New convention-specific constants go through `config.py`, not literals
- [ ] No personal/private identifiers or paths from your corpus in code, tests, fixtures, or docs
