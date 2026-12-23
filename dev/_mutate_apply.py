"""Apply one named mutation to a copy of a consult module. Used by mutate.sh.

Each mutation reverses exactly one guard. If an anchor no longer matches, this exits
non-zero rather than silently doing nothing -- a mutation that fails to apply and then
"passes" would be the same false green the guards exist to catch.
"""
import io
import os
import sys

MUTATIONS = {
    # --- the false-green gate ---------------------------------------------------------
    "M1": [("    def finish(verdict, reason):",
            "    def finish(verdict, reason):\n        return out  # M1")],
    "M2": [("        best = None\n        for verdict, rx, src in _COMPILED:",
            "        best = None\n        for verdict, rx, src in []:")],
    # Anchored on the trailing comment so this targets the MAIN nonce check, not the
    # identically-worded one inside the proof-of-reading block. The first version matched the
    # wrong occurrence and reported "0 failures" -- the harness caught it.
    "M3": [("    # (Grok 4.6, 2026-08-22, wrong-REFUSAL #7.)\n"
            '    if nonce and nonce.lower() not in (text or "").lower():',
            "    # (Grok 4.6, 2026-08-22, wrong-REFUSAL #7.)\n    if False:")],
    "M4": [("            if os.path.getmtime(cand) < started_at:\n                return False",
            "            if False:\n                return False"),
           ("            if mt >= started_at and _carries_nonce(p):",
            "            if True and _carries_nonce(p):")],
    # --- the 2026-08-22 consult round's findings -------------------------------------
    "R1": [("            if m.start() > REFUSAL_HEAD_CHARS or len(stripped) > REFUSAL_MAX_CHARS:\n"
            "                continue",
            "            if False:\n                continue")],
    "R3": [('    provs = meta.get("answered_providers")',
            '    provs = None')],
    "R4": [('    if meta.get("cli_error"):', "    if False:")],
    "R5": [("            if os.path.dirname(os.path.realpath(cand)) != plans_real:",
            "            if False:"),
           ("            if os.path.getmtime(cand) < started_at:\n                return False",
            "            if False:\n                return False")],
    "R6": [("    if not looks_like_review(text):", "    if False:")],
    # --- round 2 (consult-on-consult) --------------------------------------------
    "S1": [("            return _carries_nonce(cand)", "            return True"),
           ("            if mt >= started_at and _carries_nonce(p):",
            "            if mt >= started_at:")],
    # Re-anchored 2026-08-25: the narration-shell guard added a third clause to this
    # condition. The old anchor stopped matching and mutate.sh refused loudly, which is the
    # behaviour it was built for -- a mutation that silently stops applying would report a
    # guard as tested when nothing exercises it.
    "S2": [("            if (len(stripped) >= MIN_REVIEW_CHARS\n"
            "                    and looks_like_review(text, strong_only=True)\n"
            "                    and not is_narration_shell(text)):",
            "            if False:")],
    "S3": [("    # (Grok 4.6, 2026-08-22, wrong-REFUSAL #7.)\n"
            '    if nonce and nonce.lower() not in (text or "").lower():',
            "    # (Grok 4.6, 2026-08-22, wrong-REFUSAL #7.)\n"
            '    if nonce and nonce not in (text or ""):')],
    "S4": [("        if assistant:", "        if False:")],
    "M5": [('    if _strip_noise(text) == "":', '    if (text or "") == "":')],
    "M6": [("            if isinstance(val, str):\n                return val, meta",
            "            if False:\n                return val, meta")],
    # --- round 3: proof of reading replaces the shape heuristics ---------------------
    # Re-anchored 2026-08-25: the proof-of-reading bypass was extracted into
    # proof_outranks() so the plan-file recovery path could also reach it, which inverted
    # the test into an early return. `if True:` now means "never take the bypass", exactly
    # as `if False:` did against the old shape.
    "T1": [('        if ch is None or ch["asked"] < 1 or ch["matched"] < ch["asked"]:\n            return None',
            "        if True:\n            return None")],
    "T2": [('    if ch is not None and ch["asked"] and (ch["matched"] * 2 <= ch["asked"] or (',
            "    if False and ((")],
    "T3": [("            if (len(stripped) >= MIN_REVIEW_CHARS",
            "            if (True or len(stripped) >= MIN_REVIEW_CHARS")],
    # Re-anchored 2026-08-25 with T1: the proof-of-reading bypass was extracted into
    # proof_outranks() so the plan-file path could reach it, and this nonce check lost four
    # spaces of indent in the move. Same guard, same intent.
    "T4": [('        if nonce and nonce.lower() not in (text or "").lower():\n'
            "            return finish(NONCE_MISSING,",
            "        if False:\n            return finish(NONCE_MISSING,")],
    # --- resilience: interruption, retry, suspend (2026-08-22 readiness review) -------
    # U1  answers held in memory until every seat finished -- the original defect
    # Re-anchored 2026-12-19: answers are staged (stage=) and the run block is inside a
    # try/finally, four spaces deeper. Same guard.
    "U1": [("                    write_seat_result(out_dir, idx + 1, results[idx], stage=_stage)\n"
            "                    checkpoint_seat(out_dir, idx + 1, results[idx], stage=_stage)",
            "                    pass  # U1")],
    # U2  a resume archives the very files it is meant to keep
    # Re-anchored 2026-08-25: clear_round_dir returns (dest, stragglers) now -- a move it
    # could not complete used to be swallowed -- so the caller unpacks a pair. Same guard:
    # a resume must not archive the very seats it is meant to keep.
    # Re-anchored 2026-09-24: the archiver now takes the names the brief protects, read
    # first inside the same branch.
    # Re-anchored 2026-12-19: the archiver runs after the consent check, in its own branch.
    "U2": [("    if not resume:\n        # A killed earlier run's staged answers",
            "    if True:\n        # A killed earlier run's staged answers")],
    # U3  a resume grades old seats against a NEW nonce
    "U3": [('        nonce = prev.get("nonce")\n', "        pass  # U3\n"),
           ('    challenges = dict(_secret.get("challenges") or {})', '    challenges = {}')],
    # U4  no retry at all
    "U4": [('    if (attempt < max_attempts and res["verdict"] in V.TRANSIENT\n            and not _round_stopping()):',
            "    if False:")],
    # U5  a sleeping machine is recorded as a seat that timed out
    "U5": [("        if suspended:", "        if False:")],
    # U6  --quick stops saying what the one-seat tier is
    "U6": [('"consult: --quick -- ONE seat (%s). Ask for --tier 3 when a published number "',
            '"consult: --quick (%s). "')],
    # U7  the brief is secured AFTER the archiver -- i.e. not at all (an outside caller)
    "U7": [("    brief_path, brief_was_inside = secure_brief(brief_path, out_dir)",
            "    brief_path, brief_was_inside = brief_path, False")],
    # U8  a round-level precondition failure goes back to looking like a vendor problem
    "U8": [('            print("consult: NOT STARTED -- %s" % e)\n            print("consult: no seat was dispatched; this is not a model or quota failure.")',
            '            print("consult: NOT STARTED -- %s" % e)\n            pass  # U8')],
    # --- 2026-08-25: the backgrounding failure ---------------------------------------
    # V1  the launch failure goes back to hiding inside CRASHED
    "V1": [("    if launch_failed(returncode, out[\"chars\"], stderr):", "    if False:")],
    # V2  only the unsigned spelling of the exit status is recognised
    "V2": [("DLL_INIT_FAILED_EXITS = (3221225794, -1073741502)",
            "DLL_INIT_FAILED_EXITS = (3221225794,)")],
    # V3  a seat that DID produce output is also filed as a launch failure (over-wide)
    "V3": [("    return rc in DLL_INIT_FAILED_EXITS and not (chars or 0)",
            "    return rc in DLL_INIT_FAILED_EXITS")],
    # V4  same-vendor failures count as evidence of a local fault (over-wide)
    "V4": [("        if len(provs) < 2:\n            continue",
            "        if False:\n            continue")],
    # --- 2026-08-25: narration wearing a review's clothes (grok-fast, 578.9s / 741 chars) -
    # W1  the re-routing is gone: a narration shell is blamed on the model again
    "W1": [("    if is_narration_shell(text):", "    if False:")],
    # W2  narration with two code spans defeats a MEASURED refusal string again
    "W2": [("                    and not is_narration_shell(text)):", "                    ):")],
    # W3  the narration OPENER stops being required -- every unstructured review is a shell
    "W3": [("    if not _NARRATION.match(stripped):\n        return False",
            "    if False:\n        return False")],
    # W4  file:line stops outranking the opener -- a real review that narrates is discarded
    "W4": [("    if _FILE_LINE.search(stripped):\n        return False",
            "    if False:\n        return False")],
    # W5  an explicit all-clear stops outranking the opener -- clean reviews become refusals
    "W5": [("    return not _ALL_CLEAR.search(stripped)", "    return True")],
    # W6  ORDERING: the challenge gate pre-empts the narration gate again, so a seat that
    #     read 1.17M tokens is recorded as having shown "no evidence" it opened the files.
    "W6": [("    if is_narration_shell(text):",
            '    if ch is not None and ch["matched"] and is_narration_shell(text):')],
    # --- the 2026-08-25 FALSE RED: a seat that read the files, refused ------------------
    # Each of these restores the code EXACTLY as it stood when the live round recorded
    # Sonnet 5 as CHALLENGE_MISSED 0/2 for quotes that were in the text the gate had just
    # adopted. The suite was written after that fix had already landed, so these mutations
    # are how it is watched fail against the real defect rather than merely re-asserting
    # current behaviour.
    #
    # X1: the challenge is scored once, against stdout, and never re-scored after the plan
    # body is merged. THE LIVE DEFECT.
    "X1": [("                ch = challenge_result(text, challenge)\n"
            "                if ch is not None:\n"
            '                    out["challenge"] = {"asked": ch["asked"], "matched": ch["matched"]}',
            "                pass  # X1")],
    # X2: adoption gated on a bare length comparison, so a verbose stdout summary
    # suppresses a shorter real report. Latent -- NOT what fired live.
    "X2": [('            if body.strip() and (\n'
            '                    (nonce and nonce.lower() in body.lower())\n'
            '                    or len(body.strip()) > out["chars"]):',
            '            if len(body.strip()) > out["chars"]:')],
    # X3: the proof-of-reading bypass exists only at the stdout call site, so a seat whose
    # evidence lives in a plan file can never reach it -- the bypass becomes a property of
    # the transport instead of the review.
    "X3": [("                proven_pf = proof_outranks(ch, text)",
            "                proven_pf = None")],
    # X4: adoption on a non-empty body ALONE. `_carries_nonce` returns True unconditionally
    # when `nonce` is falsy, so this adopts any stray .md written into the plans directory
    # during the run -- including the parent session's.
    "X4": [('            if body.strip() and (\n'
            '                    (nonce and nonce.lower() in body.lower())\n'
            '                    or len(body.strip()) > out["chars"]):',
            "            if body.strip():")],
    # --- 2026-08-25: the usage scan's untested failure modes (Z) --------------
    # Z1  the brief checklist stops speaking at all
    "Z1": [("    if not text:\n        return []\n    designish =",
            "    if True:\n        return []\n    designish =")],
    # Z2  PREMISE fires on a pure defect hunt too -- the noise that trains readers to skip it
    "Z2": [("        elif design_only and not designish:\n            continue",
            "        elif False:\n            continue")],
    # Z7  CLASS fires on every brief, not only fix briefs -- noise that trains readers to skip it
    "Z7": [("            if not fixish:\n                continue",
            "            if False:\n                continue")],
    # Z3  the archiver swallows a failed move again: a stale file reads as part of this round
    "Z3": [("    return dest, stragglers\n", "    return dest, []\n")],
    # Z4  the probe loses its retry -- a 30s network blip costs a whole provider again
    "Z4": [("PROBE_ATTEMPTS = 2", "PROBE_ATTEMPTS = 1")],
    # Z5  the probe retries ANY failure, spending a second vendor quota on a quota wall
    "Z5": [("        if verdict not in V.TRANSIENT:\n            break",
            "        if False:\n            break")],
    # Z6  a vendor network drop goes back to reading like a broken local install
    "Z6": [('    (CRASHED, r"Connection lost, reconnecting", '
            '"cursor-agent, vendor network drop 2026-08-25"),\n', "")],
    # --- 2026-08-25: ROUND.json contradicting the files it names (N) ----------------------
    # N1  the reconciliation never runs: a resumed row is published from the stale snapshot
    "N1": [('        if not _r or not _r.get("resumed"):\n            continue',
            "        if True:\n            continue")],
    # N2  the correction is applied SILENTLY -- one unexplained number swapped for another
    "N2": [('        reconciled.append({"seat": _r["seat"],', "        _skip = ({"
            '"seat": _r["seat"],')],
    # N3  reconciled against the START-OF-ROUND snapshot instead of the checkpoint on disk,
    #     which is the original defect restated
    "N3": [('    _fresh = (_fresh_data.get("seats") or {}) if isinstance(_fresh_data, dict) else {}',
            "    _fresh = done")],
    # N4  a seat that RAN is also overwritten from the checkpoint -- the same defect,
    #     pointed the other way
    "N4": [('        if not _r or not _r.get("resumed"):', "        if not _r:")],
    # --- the Claude seat's auth-status probe (test_auth_probe_20260925.py) ---------------
    # A1  any oauth_token passes, injected or not -- the bec8d9b overcorrection
    "A1": [("(method == \"oauth_token\" and own_token)", "(method == \"oauth_token\")")],
    # A2  an API key beside the injected token no longer refuses
    "A2": [("first_party and not keys and (", "first_party and (")],
    # A3  back to the 2026-09-24 incident: only `claude.ai` passes, every seat a false red
    "A3": [("method == \"claude.ai\" or (method == \"oauth_token\" and own_token)",
            "method == \"claude.ai\"")],
    # A5  a key the CLI reports only as `apiKeySource` (authMethod unchanged) passes
    "A5": [("    if st.get(\"apiKeySource\") and st.get(\"apiKeySource\") not in keys:",
            "    if False:")],
    # A4  an API key stored AS CLAUDE_CODE_OAUTH_TOKEN passes as a setup-token
    "A4": [("injected.startswith(\"sk-ant-oat\") and injected == claude_oauth_token()",
            "injected == claude_oauth_token()")],
    # --- the dispatch engine ----------------------------------------------------------
    # E1 is the bug this skill found in ITSELF: decoding a PowerShell redirect as UTF-8.
    "R2": [("    return (\"Read the file at %s in full and carry out exactly",
            "    return (\"Include the token \" + str(nonce) + \" and read %s")],
    "E1": [("    for bom, enc in boms:", "    for bom, enc in []:"),
           ("    if raw.count(bytes([0])) > len(raw) // 4:", "    if False:")],
    # E2  the generated .ps1 loses its BOM, so WinPS 5.1 misreads a non-ASCII temp path
    "E2": [('with io.open(ps1, "w", encoding="utf-8-sig", newline="\\r\\n") as fh:',
            'with io.open(ps1, "w", encoding="utf-8", newline="\\r\\n") as fh:')],
    "E3": [("            if len(a) >= 3 and a.lower() in t:\n                return key",
            "            if True:\n                return key")],
    "E4": [('    if meta["provider_count"] < want:',
            "    if False:")],
    # E5  the API keys join the base allow-list, so a seat that lists nothing carries them
    "E5": [('    "PATH", "PATHEXT", "HOME",',
            '    "PATH", "PATHEXT", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "HOME",')],
    # --- a seat that SAYS it did not review (test_declared_coverage_20261001.py) ----------
    # D1  the proof-of-reading bypass returns OK again -- an earlier regression
    "D1": [("        declared = declared_coverage(text)\n        if declared:\n"
            "            return declared_finish(declared, \"it reproduced",
            "        declared = None\n        if declared:\n"
            "            return declared_finish(declared, \"it reproduced")],
    # D2  the ordinary path's last `return out` stops checking (a round without --repo)
    "D2": [("    declared = declared_coverage(text)\n    if declared:\n"
            "        return declared_finish(declared, \"an answer that passed",
            "    declared = None\n    if declared:\n"
            "        return declared_finish(declared, \"an answer that passed")],
    # D3  the broad `I did not review` that took a complete answer skipping unasked extras
    "D3": [(r'    (PARTIAL_REVIEW, r"\bI did not review (?:items?|questions?|sections?|parts?|areas?) \d",',
            r'    (PARTIAL_REVIEW, r"\bI did not review\b",')],
    # D4  code spans are read as the seat's words -- a review quoting this gate is refused
    "D4": [("    blanked = _CODE_SPAN.sub(lambda m: re.sub(r\"[^\\n]\", \" \", m.group(0)), text)",
            "    blanked = text")],
    # D5  a phrase inside double quotes is read as the seat's own declaration
    "D5": [("            if _inside_double_quotes(lines[n], col):", "            if False:")],
    # D6  bold markers kept: "I did **not** review items 1, 2 and 4" no longer matches
    "D6": [("    plain = _BOLD.sub(\"\", blanked)", "    plain = blanked")],
    # D7  the evidence is the line's first 300 chars again, cut before the phrase
    "D7": [("            evidence = (\"...\" if a else \"\") + orig[n][a:at + 200].strip()",
            "            evidence = orig[n].strip()[:300]")],
    # D8  the column is not mapped back past the dropped bold markers
    "D8": [("            at = _unbolded_col(blanked_lines[n], col)", "            at = col")],
    # --- --resume merges (test_resume_merge_20260928.py) --------------------------------
    # K1  the round-62 defect: answered seats off this run's roster are dropped again
    "K1": [("    for name, prior in sorted(done.items(), key=lambda kv: kv[1].get(\"idx\") or 0):",
            "    for name, prior in []:")],
    # K2  a failed earlier row is merged too, and reads as part of this run
    "K2": [("        if name in in_roster or prior.get(\"verdict\") != V.OK:",
            "        if name in in_roster:")],
    # K3  a seat on the roster is merged a second time
    "K3": [("    in_roster = set(r[\"seat\"] for r in results if r)", "    in_roster = set()")],
    # K4  answered seats are probed again -- a probe can evict them or buy a re-review
    "K4": [("                                answered=answered,\n                                may_contact",
            "                                answered=(),\n                                may_contact")],
    # K5  a seat asked for by name is taken as another ask's substitute, so an answered seat
    #     is placed twice (`--seats sol,opus` after opus answered for sol)
    "K5": [("            if cand != key and cand in asked_by_name:",
            "            if False:")],
    # --- the free seat's environment (test_free_seat_20261006.py) ----------------------
    # F1  PWD is never pointed at the seat's cwd: opencode works in the caller's folder
    "F1": [("    if not seat.get(\"pwd_from_cwd\"):\n        return env",
            "    if True:\n        return env")],
    # F2  a review run inherits the caller's PWD
    "F2": [("    env = env_for_cwd(seat, env0, cwd, cfg)",
            "    env = env0")],
    # F3  a probe inherits the caller's PWD
    "F3": [("        penv = env_for_cwd(seat, env, cwd, cfg)", "        penv = env")],
    # F4  set_env is ignored: opencode refuses to read the brief planted outside the repo
    "F4": [("    for k, v in (seat.get(\"set_env\") or {}).items():",
            "    for k, v in {}.items():")],
    # F5  an opencode error event is dropped again: a 503 reads as the model's prose
    "F5": [("        if saw_error:\n            # No answer",
            "        if False:\n            # No answer")],
    # F6  part.text is not read: every real opencode answer is graded as raw NDJSON again
    "F6": [("                if not (isinstance(v, str) and v.strip()):\n                    v = part.get(key)\n",
            "")],
    # --- the second release review, 2026-12-10 (test_release_hardening_20261210.py) ------
    # H1  half the planted quotes are enough to skip the review gates again
    "H1": [('        if ch is None or ch["asked"] < 1 or ch["matched"] < ch["asked"]:\n            return None',
            '        if ch is None or ch["matched"] < max(1, (ch["asked"] + 1) // 2):\n            return None')],
    # H2  a failed process with a long answer is a review on length and nonce alone
    #     (re-targeted 1.2: the no-challenge half is now its own UNVERIFIED_EXIT branch)
    "H2": [('        if ch is None or ch["asked"] < 1:\n            # NO CHALLENGE, SO',
            '        if False:\n            # NO CHALLENGE, SO'),
           ('        if ch["matched"] < ch["asked"]:\n            return finish(CRASHED, "exit %s: a failed',
            '        if False:\n            return finish(CRASHED, "exit %s: a failed')],
    # H3  a stream with no model text is graded on its raw JSON
    "H3": [('            meta["no_answer_text"] = True\n            return "", meta',
            '            return raw, meta')],
    # H4  a JSON answer without its result field is graded on the whole wrapper
    "H4": [('            meta["no_answer_field"] = field\n            return "", meta',
            '            return raw, meta')],
    # H5  the nonce is written into the round folder the seats can read
    "H5": [('    _ck.pop("nonce", None)', '    _ck["nonce"] = nonce')],
    # H6  a mismatched --resume carries on as a resume and keeps the old seats
    "H6": [('        # to a different brief.\n        resume = False', '        # to a different brief.\n        pass')],
    # H7  the binding forgets --repo
    "H7": [('"repo": os.path.normcase(os.path.abspath(repo)) if repo else None,', '"repo": None,')],
    # H8  consent is by name again
    "H8": [('    return rec.get("fingerprint") == consent_fingerprint(seat, cfg, env)',
            '    return True')],
    # H9  an unapproved seat is probed before consent
    "H9": [('            if may_contact is not None and not may_contact(cand):', '            if False:')],
    # H10 a round that named its seats is complete on providers alone
    "H10": [('                             and not _unanswered})', '                             and True})')],
    # H11 helper commands ignore the user's env.strip
    "H11": [('    if cfg is None:\n        cfg = _ACTIVE["cfg"]', '    pass')],
    # H12 a .ps1 seat that cannot start exits 0
    "H12": [('        lines.append("  exit 127")', '        lines.append("  exit 0")'),
            ('        lines.append("  exit 127")', '        lines.append("  exit 0")')],
    # H13 Ctrl-C leaves the seat's tool running
    "H13": [('    except BaseException:\n        # Ctrl-C', '    except ValueError:\n        # Ctrl-C')],
    # H14 the drift probe runs codex with this process's whole environment
    "H14": [('        run_env = consult.env_for_cwd(seat or {}, dict(env or {}), cwd)',
             '        run_env = dict(os.environ)')],
    # H15 a stripped PWD is put back for a PWD seat
    "H15": [('    if "PWD" in stripped:\n        return env', '    if False:\n        return env')],
    # --- the third release review, 2026-12-10 (test_release_hardening_r3_20261210.py) -----
    # J1  one challenge for the whole round: every seat gets the same quotes
    "J1": [('                                          exclude=_taken, avoid_text=_avoid_all)',
            '                                          exclude=(), avoid_text="")'),
           ('seat_nonce(_seat_key(nonce, _s, generations),\n                                                           "challenge:" + _s)', 'nonce')],
    # J2  the round token is published in ROUND.json again
    "J2": [('        "nonce_sha256": meta["nonce_sha256"],', '        "nonce": nonce,')],
    # J3  the missing token is spelled out in the reason
    "J3": [('"the seat\'s planted brief token is absent -- the seat did not read "\n                      "the brief")',
            '"the planted nonce %r is absent" % nonce)')],
    # J4  half the quotes pass the ordinary path again
    "J4": [('(ch["matched"] * 2 <= ch["asked"] or (', '(ch["matched"] * 2 < ch["asked"] or (')],
    # J5  an OK no longer says what it rests on
    "J5": [('    out["proof"] = proof_label(ch, nonce, seat)\n    out["repairable"] = False\n    return out\n\n\ndef proof_label',
            '    out["repairable"] = False\n    return out\n\n\ndef proof_label')],
    # J6  an unknown exit status counts as a clean one
    "J6": [('    if returncode != 0:\n', '    if returncode not in (0, None):\n')],
    # J7  the echo check is exact and ignores short lines again
    "J7": [('        return " ".join(re.sub(r"^\\s*(?:(?:[>*#-]+|\\d+[.)])\\s*)+", "", ln).split())', '        return ln.strip()')],
    # J8  a result event in a stream is not read
    "J8": [('for key in ("text", "content", "message", "result"):', 'for key in ("text", "content", "message"):')],
    # J9  late stream errors stay in meta and never reach the result
    "J9": [('    if meta.get("stream_errors"):\n        out["stream_errors"]', '    if False:\n        out["stream_errors"]')],
    # J10 a named folder is bound by its path only
    "J10": [('        if os.path.isdir(path):\n            for dp, dn, fn in os.walk(path):', '        if False:\n            for dp, dn, fn in os.walk(path):')],
    # J11 a named seat with no row is not counted
    "J11": [('    _owed = [resolve_alias(cfg, x) or x for x in (requested or [])]\n', '    _owed = []\n')],
    # J12 the fingerprint forgets set_env and friends
    "J12": [('            "probe_argv": seat.get("probe_argv"), "set_env": seat.get("set_env"),\n', '')],
    # J13 the probe command contacts a seat without consent
    "J13": [('        if missing:\n            _print_consent_needed(cfg, missing,', '        if False:\n            _print_consent_needed(cfg, missing,')],
    # J14 Ctrl-C in a parallel round leaves the seats running
    "J14": [('            n_killed = kill_live_seats(_rid)', '            n_killed = 0')],
    # J15 a script shim that sets no exit code is 127 again
    "J15": [('{ if ($ok) { exit 0 } else { exit 1 } }', '{ exit 127 }')],
    # J16 the manifest drops proof and warnings
    "J16": [('                    "stderr_warning", "exit_warning", "stream_errors", "proof",', '                    "stderr_warning",')],
    # J17 the drift probe contacts a seat without consent (model_drift.py)
    "J17": [('        if not may_contact(cfg, n):', '        if False:')],
    # J19 a seat that says it did not review is filed as a missed challenge, not in its words
    "J19": [('        if _said:\n', '        if False:\n')],
    # J18 the drift probe lends the first seat's environment to every seat (model_drift.py)
    "J18": [('        runner = runners[name]\n', '        runner = runners[seats[0][0]]\n')],
    # --- the fourth release review, 2026-12-10 (test_release_hardening_r4_20261210.py) -----
    # P1  a sweep no longer stops new seats from starting
    "P1": [('            _STOPPED_ROUNDS.add(rid)\n', '            pass\n')],
    # P2  a killed seat's worker launches its retry anyway
    "P2": [('            and not _round_stopping()):', '            and True):')],
    # P3  an exited process is still killed by its (possibly reused) PID
    "P3": [('    if IS_WINDOWS and proc.poll() is not None:\n        return []\n', '')],
    # P4  run_seat contacts a seat with no consent when called directly
    "P4": [('    if not consented(cfg, name):\n        raise ConsentNeeded([name], [seat], "(not started)")\n    # The nonce goes',
            '    # The nonce goes')],
    # P5  the fingerprint reads no effective destination
    "P5": [('            "effective": _effective_destination(seat, cfg, env),\n', '            "effective": None,\n')],
    # P6  "unset" and "the default URL" are different destinations again
    "P6": [('            if v == _DEFAULT_URLS.get(k):\n                continue\n', '')],
    # P7  the round token is short again
    "P7": [('    nonce = nonce or ("CONSULT-%s" % uuid.uuid4().hex.upper())', '    nonce = nonce or ("CONSULT-%s" % uuid.uuid4().hex[:12].upper())')],
    # P8  a resumed seat keeps its old token and lines
    "P8": [('        if _s in answered or (_s in challenges and not resume):', '        if _s in answered or _s in challenges:')],
    # P9  a resume reuses an OK row whose answer file is gone
    "P9": [('            done.pop(n)\n', '            pass\n')],
    # P10 a challenge line may sit in the brief
    "P10": [('                 and V._norm_quote(t_)[:V._PREFIX] not in (avoid_text or "")]', ']')],
    # P11 one line per file only: a one-file brief gets one quote
    "P11": [('    for _pass in range(count):', '    for _pass in range(1):')],
    # P12 completion ignores implicit requests
    "P12": [('                    "requested_keys": [k for k, _ in names if k in cfg["seats"]],', '')],
    # P13 a stream's final result loses to a longer interim message
    "P13": [('        if finals and not final_error:\n', '        if False:\n')],
    # P14 a non-terminating Write-Error inside a .ps1 shim counts as success
    "P14": [('  $ok = $? -and ($Error.Count -eq 0)', '  $ok = $?')],
    # P15 echo is counted by lines, not characters
    "P15": [('    return sum(len(ln) for ln in lines if ln in src) / total', '    return sum(1 for ln in lines if ln in src) / float(len(lines))')],
    # P16 the probe contacts a seat with no consent when called directly
    "P16": [('    if not consented(cfg, name, env=env):\n        raise ConsentNeeded([name], [seat], "(not started)")', '    if False:\n        raise ConsentNeeded([name], [seat], "(not started)")')],
    # --- the fifth release review, 2026-12-10 (test_release_hardening_r5_20261210.py) -----
    # Q1  stopping one round stops every round (and probes) in the process
    "Q1": [('        if rid is not None and rid in _STOPPED_ROUNDS:\n            return "", "consult: the round was',
            '        if _STOPPED_ROUNDS:\n            return "", "consult: the round was')],
    # Q2  stopping one round kills another round's seats
    "Q2": [('        procs = [p for p, r in _LIVE_PROCS.items() if rid is None or r == rid]',
            '        procs = list(_LIVE_PROCS)')],
    # Q3  a seat stopped by an interrupt still writes its row
    "Q3": [('                    if _rid in _STOPPED_ROUNDS and results[idx].get("verdict") != V.OK:\n                        return\n', '')],
    # Q4  dispatch sends without consent
    "Q4": [('    if not consented(cfg, name, env=env0):\n        raise ConsentNeeded([name], [seat], "(not sent)")\n', '')],
    # Q5  the fingerprint misses OPENCODE_CONFIG_DIR
    # (the user-config fingerprint of round 8 also reads it, so both are removed)
    "Q5": [('"OPENCODE_CONFIG", "OPENCODE_CONFIG_DIR",', '"OPENCODE_CONFIG",'),
           ('        d = env.get("OPENCODE_CONFIG_DIR") or os.path.join(', '        d = os.path.join(')],
    # Q6  variable names are compared case-sensitively
    "Q6": [('        k = k0.upper() if IS_WINDOWS else k0\n', '        k = k0\n')],
    # Q7  the fingerprint forgets the working folder
    "Q7": [('            "cwd": seat.get("cwd"),\n', '')],
    # Q8  pass_env order counts as a new destination
    "Q8": [('"pass_env": sorted(seat.get("pass_env") or []),', '"pass_env": seat.get("pass_env"),')],
    # Q9  an environment that cannot be built matches a consent recorded under the same error
    "Q9": [('    if "error" in _effective_destination(seat or {}, cfg, env):\n        return False\n', '')],
    # Q10 quotes from one file stand for a review of several
    "Q10": [('ch.get("files_matched", 0) < ch.get("files", 1)', 'False')],
    # Q11 two planted lines share the prefix the scorer matches on
    "Q11": [('                key = full[:V._PREFIX]', '                key = full')],
    # Q12 a re-run seat may get its old lines back at new positions
    "Q12": [('                               + [V._norm_quote(x[2]) for x in used.get(_s, []) if len(x) > 2])', '                               )')],
    # Q13 an answered seat with no stored challenge is given fresh lines after the fact
    "Q13": [('        if _s in answered or (_s in challenges and not resume):', '        if _s in challenges and (_s in answered or not resume):')],
    # Q14 a changed answer file is reused on resume
    "Q14": [('                     os.path.join(out_dir, r.get("file") or "-")) != r.get("sha256"))]', '                     os.path.join(out_dir, r.get("file") or "-")) is None)]')],
    # Q15 a key that does not match the progress file is used anyway
    "Q15": [('        elif not _was or _was != _hlr.sha256(_key.encode("utf-8")).hexdigest():', '        elif False:')],
    # Q16 a reused answer is credited to this pass's request
    "Q16": [('        if not res.get("resumed") or "substituted_for" not in res:', '        if True:')],
    # Q17 a quote nested in a list escapes the echo check
    "Q17": [('(?:(?:[>*#-]+|\\d+[.)])\\s*)+', '(?:[>*#-]+|\\d+[.)])\\s*')],
    # Q18 a stream's error result is taken as the answer
    "Q18": [('            if role == "result" and ev.get("is_error"):', '            if False:')],
    # Q19 a consent refusal inside a worker reads as a crash
    "Q19": [('    if isinstance(e, ConsentNeeded):', '    if False:')],
    # Q20 a token-only round from a brief that quotes its files says the brief named none
    "Q20": [('    elif named_paths:\n        # Say WHY', '    elif False:\n        # Say WHY')],

    # ---- round 6 (tests/test_release_hardening_r6_20261210.py)
    # G1  a project's own opencode/codex settings no longer stop the seat
    "G1": [('    if _pc:\n        if cleanup:', '    if False:\n        if cleanup:')],
    # G2  a --restricted Claude seat is stopped by settings it never reads
    "G2": [('    if tool == "claude" and "--restricted" in (seat.get("argv") or []):\n        names = ()\n', '')],
    # G3  a line contained in another planted line is planted too
    "G3": [('if any(key in f_ for f_ in seen_full) or any(s_ in full for s_ in seen_text):', 'if key in seen_text:')],
    # G4  a line whose scored prefix is in the brief is planted
    "G4": [('V._norm_quote(t_)[:V._PREFIX] not in (avoid_text', 'V._norm_quote(t_) not in (avoid_text')],
    # G5  interim text is graded after the tool's own failed result
    "G5": [('        if final_error:\n', '        if False:\n')],
    # G6  one substitute answer counts for two requests
    "G6": [('{r.get("substituted_for") or r["seat"] for r in ok}', '{r["seat"] for r in ok} | {r.get("substituted_for") for r in ok}')],
    # G7  a dropped answer is said to be asked again, and is not
    "G7": [('        if _gone_for:\n            requested = list(', '        if False:\n            requested = list(')],
    # G8  a progress file with no key hash is trusted
    "G8": [('        elif not _was or _was != _hlr', '        elif _was and _was != _hlr')],
    # G9  a progress file taken over mid-round corrects this round
    "G9": [('    if _fresh and _fresh_key != _hl.sha256', '    if False and _fresh_key != _hl.sha256')],
    # G10 a stop discards an answer that had already finished
    "G10": [(' and results[idx].get("verdict") != V.OK:\n                        return', ':\n                        return')],
    # ---- round 7 (same file)
    # G11 the single-seat command lets a refused seat escape as a traceback
    "G11": [('        except ProjectConfigRefused as e:\n            print("consult: NOT SENT -- %s %s" % (key, e))\n            return 3\n', '        except ZeroDivisionError:\n            return 3\n')],
    # G12 settings above a linked project are missed
    "G12": [('    start = os.path.realpath(cwd)', '    start = os.path.abspath(cwd)')],
    # G13 a short line inside the tail of a long one is planted with it
    "G13": [('if any(key in f_ for f_ in seen_full) or', 'if any(key in f_[:V._PREFIX] for f_ in seen_full) or')],
    # G14 a success followed by a failed result is graded as the success
    "G14": [('        if finals and not final_error:\n', '        if finals:\n')],
    # G15 a probe token inside a CLI error counts as a live seat
    "G15": [('    if nonce and nonce in (text or "") and not _meta.get("cli_error"):', '    if nonce and nonce in (text or ""):')],
    # ---- round 8 (tests/test_release_hardening_r8_20261210.py)
    # B1  the single-seat command plants no file challenge
    "B1": [('            r = run_seat(cfg, key, safe_brief, nonce, repo=a.repo, challenge=challenge,', '            r = run_seat(cfg, key, safe_brief, nonce, repo=a.repo,')],
    # B2  a named file left without a planted line goes unsaid
    "B2": [('            if _got and _miss:', '            if False:')],
    # B3  the proof does not say how many files the quotes covered
    "B3": [('        return "quoted %d of %d planted lines from %d of %d file(s) quoted from" % (\n            ch["matched"], ch["asked"], ch.get("files_matched", 0), ch.get("files", 1))', '        return "quoted %d of %d planted lines" % (ch["matched"], ch["asked"])')],
    # B4  consent ignores the tool's own user config
    "B4": [('            "user_config": _child_user_config(seat, cfg, env)}', '            "user_config": {}}')],
    # B5  consent ignores Codex's own config
    "B5": [('    elif tool == "codex":\n        paths', '    elif False:\n        paths')],
    # ---- round 9 (tests/test_release_hardening_r9_20261211.py)
    # Y1  Codex's config is matched line by line again (misses a multi-line string)
    "Y1": [('        what = (_codex_routing(text) if tool == "codex"', '        what = ([ln.strip() for ln in text.splitlines() if "base_url" in ln] if tool == "codex"')],
    # Y2  OpenCode's {file:...} substitution is not followed
    "Y2": [('                out["file"][ref] = fh.read()', '                out["file"][ref] = None')],
    # Y3  OpenCode's {env:...} substitution is not followed
    "Y3": [('            out["env"][ref] = env.get(ref)', '            out["env"][ref] = None')],
    # Y4  consent reads this process's config folder, not the child's
    "Y4": [('            "user_config": _child_user_config(seat, cfg, env)}', '            "user_config": user_config_routing(seat)}')],
    # Y5  without a TOML reader, Codex's own bookkeeping asks again
    "Y5": [('        return _codex_routing_text(text)', '        return {"whole_file": text}')],
    # Y6  without a TOML reader, a multi-line string can hide a routing change
    "Y6": [("    if '\"\"\"' in text or \"\'\'\'\" in text:\n        return {\"whole_file\": text}\n    kept", '    kept')],
    # Y7  without a TOML reader, a quoted [header] after an own table stays "own"
    "Y7": [('            own = (m.group(1) or m.group(2) or m.group(3)) in _CODEX_OWN_TABLES\n            root = False\n        elif ln.lstrip().startswith("["):\n            own = False', '            own = m.group(3) in _CODEX_OWN_TABLES if m.group(3) else own\n            root = False\n        elif False:\n            own = False')],
    # ---- v1.1 debate mode (tests/test_debate_20261218.py)
    # L1  a quote that is not in the source is kept
    "L1": [('        return dict(q, status="struck", reason="not found in %s (%s)" % (eid, ev["name"]))', '        return dict(q, status="verified", reason="", found_line=0)')],
    # L2  a too-short quote is kept
    "L2": [('    if len(needle) < min_chars:', '    if False:')],
    # L3  a wrong calculation is accepted
    "L3": [('    if abs(got - val) <= tol:', '    if True:')],
    # L4  agreement without verified evidence settles a claim
    "L4": [('    return all(p.get("counts", False) and (verified(p["quotes"]) or _verified_check(p))\n               for p in ps)', '    return all(p.get("counts", False)\n               for p in ps)')],
    # L5  an unsupported change of mind still counts toward agreement
    "L5": [('    return all(p.get("counts", False) and (verified(p["quotes"]) or _verified_check(p))\n               for p in ps)', '    return all((verified(p["quotes"]) or _verified_check(p))\n               for p in ps)')],
    # L6  a change of mind needs no verified evidence
    "L6": [('    if changed:\n        ok = bool(verified(pos.get("changed_by")))', '    if changed:\n        ok = True')],
    # L7  the judge resolves "from evidence" without a verified deciding quote
    "L7": [('            and ruling["verdict"] is not None and verified(ruling["deciding_quotes"])):', '            and ruling["verdict"] is not None):')],
    # L8  counter-evidence does not stop the preferred pair
    "L8": [('    if (match and not ruling["counterevidence_against_majority"]', '    if (match')],
    # L9  the pair applies without an assessed dissent
    "L9": [('            and ruling["dissent_assessed"] and len(ruling["dissent_rationale"].strip()) >= 20', '            and True')],
    # L10 a three-way split qualifies for the pair
    "L10": [('    if len({p["verdict"] for p in ps.values()}) != 2:', '    if False:')],
    # L11 a critical unresolved risk does not stop the pair
    "L11": [('            and not ruling["critical_unresolved"]):', '            ):')],
    # L12 the self-preference guard never runs
    "L12": [('    return bool(other) and all(positions[lbl]["verdict"] != verdict for lbl in other)', '    return False')],
    # L13 the guard judge always concurs
    "L13": [('    return bool(ruling and ruling["action"] == "resolve" and ruling["can_resolve_from_evidence"]', '    return True or bool(ruling and ruling["action"] == "resolve" and ruling["can_resolve_from_evidence"]')],
    # L14 a claim with a missing debater goes to the judge instead of being blocked
    "L14": [('        elif any(current[cid][lbl] is None for lbl in labels):', '        elif False:')],
    # L15 model names reach the other seats
    "L15": [('    return _MODEL_WORDS.sub("[a model]", text or "")', '    return text or ""')],
    # L16 a decision is recorded against changed evidence
    "L16": [('    if changed:\n        raise FrameError("the evidence changed', '    if False:\n        raise FrameError("the evidence changed')],
    # L17 a pair member whose change of mind was unsupported still counts
    "L17": [('        if not (pa.get("counts", False) and pb.get("counts", False)):', '        if False:')],
    # L18 a guard from the judge's own provider (after substitution) confirms
    "L18": [('                    if g_prov != judge_provider and guard_concurs(grul.get(cid), v):', '                    if guard_concurs(grul.get(cid), v):')],
    # L19 a misspelt debate setting is silently ignored
    "L19": [('    if unknown:\n        # A misspelt key would otherwise', '    if False:\n        # A misspelt key would otherwise')],
    # L20 a claim with a missing debater is still debated
    "L20": [('                and all(current[cid][lbl] is not None for lbl in labels))', '                and True)')],
    # ---- v1.1 evidence, not opinion: debate side (tests/test_debate_20261218.py)
    # L21 a position with no verified quote is evidence
    "L21": [('        why.append("no verified quote, count or search")', '        pass')],
    # L22 short reasoning is accepted
    "L22": [('    if len(reason) < MIN_REASONING_CHARS:', '    if False:')],
    # L23 reasoning need not cite a verified quote's evidence id
    "L23": [('    elif not ({"E" + m for m in _EVID_RX.findall(reason)} & vids):', '    elif False:')],
    # L24 a position with no falsifier is evidence
    "L24": [('    if len((pos.get("would_change_my_mind") or "").strip()) < MIN_FALSIFIER_CHARS:', '    if False:')],
    # L25 an opinion counts toward the outcome
    "L25": [('        pos["counts"] = evidence\n        return pos', '        pos["counts"] = True\n        return pos')],
    # L26 a model-proposed command is run
    "L26": [('        return dict(dc, status="proposed", reason=', '        import subprocess as _sp\n        _sp.run(cmd, shell=True, capture_output=True)\n        return dict(dc, status="proposed", reason=')],
    # L27 a count check passes whatever the count
    "L27": [('        if got == exp:', '        if True:')],
    # L28 a preferred-pair outcome no longer says it is opinion-based
    "L28": [('        out.append("- **OPINION-BASED, not evidence.** The', '        out.append("- **The')],
    # L29 opinions are ranked level with evidence
    "L29": [('        return (0 if p and p.get("evidence_class") == "evidence" else 1, lbl)', '        return (0, lbl)')],
    # L30 a missing deterministic check is not flagged
    "L30": [('        return {"kind": None, "status": "missing", "reason": "no deterministic_check given"}', '        return {"kind": None, "status": "none", "reason": ""}')],
    # ---- v1.1 evidence, not opinion: per-finding labels (tests/test_findings_evidence_20261218.py)
    # C1  a finding with no quote and no check is not labelled an opinion
    "C1": [('    elif repro or any(x["status"] == "incomplete" for x in searches):', '    elif True:')],
    # C2  an invented quote is accepted
    "C2": [('            else:\n                rec.update(status="struck", reason="not found in %s"', '            else:\n                rec.update(status="verified", found_line=0, reason="not found in %s"')],
    # C3  a quote shorter than the minimum is checked like any other
    "C3": [('        rec = {"text": q[:300], "kind": "blockquote"}\n        if len(needle) < MIN_QUOTE:', '        rec = {"text": q[:300], "kind": "blockquote"}\n        if False:')],
    # C4  empty reasoning is not flagged
    "C4": [('    if not reasoning_ok:\n        flags.append("no_reasoning")', '    if False:\n        flags.append("no_reasoning")')],
    # C5  a missing falsifier is not flagged
    "C5": [('    if not falsifier:\n        flags.append("no_falsifier")', '    if False:\n        flags.append("no_falsifier")')],
    # C6  a reproduction step is not recognised
    "C6": [('    repro = _repro_step(fl)', '    repro = False')],
    # C7  only the first finding is labelled
    "C7": [('    out = [assess_finding(b, files) for b in blocks]', '    out = [assess_finding(b, files) for b in split_findings(text, planted)[:1]]')],
    # C8  the clause is appended on every call
    "C8": [('    if EVIDENCE_MARKER in body:\n        return False', '    if False:\n        return False')],
    # C9  a round no longer appends the clause to the seats' copy
    "C9": [('    elif F.ensure_evidence_clause(brief_path):', '    elif False:')],
    # C10 a round no longer labels its answers
    "C10": [('            _ev = F.analyze(_text, repo, _named_for_binding, skip=[out_dir, original_brief], planted=[\n', '            continue\n            _ev = F.analyze(_text, repo, _named_for_binding, skip=[out_dir, original_brief], planted=[\n')],
    # ---- findings.py, review round 1 (Sonnet, 2026-12-18)
    # C11 an inline span shorter than the minimum after normalising is checked anyway
    "C11": [('        if len(needle) < MIN_QUOTE:\n            continue', '        if False:\n            continue')],
    # C12 a quote far from its cited line is not flagged
    "C12": [('    if any(c.get("far") for c in ok_quotes):', '    if False:')],
    # C13 a heading-style numbered finding is not an item (it is dropped)
    "C13": [('ITEM_NUM = re.compile(r"^\\s{0,3}(?:#{1,6}\\s+)?', 'ITEM_NUM = re.compile(r"^\\s{0,3}')],
    # C14 a numbered line inside a fence switches the answer to numbered mode
    "C14": [('    named = any(not inf and i not in steps and', '    named = any(i not in steps and')],
    # C15 a ~~~ fence is not a fence
    "C15": [('FENCE = re.compile(r"^\\s*(`{3,}|~{3,})")', 'FENCE = re.compile(r"^\\s*(```)")')],
    # C16 a `- Why:` bullet starts a new finding
    "C16": [('        return bool(ITEM_BUL.match(ln)) and not LABEL_BULLET.match(ln)', '        return bool(ITEM_BUL.match(ln))')],
    # C17 `Test: none` is a reproduction step
    "C17": [('        if val.strip() and not NO_STEP.match(val):', '        if val.strip():')],
    # C18 any fenced block is a reproduction step
    "C18": [('            if nxt and FENCE.match(nxt[0][0]):\n                return True\n    return False', '            if nxt and FENCE.match(nxt[0][0]):\n                return True\n    return any(inf for _l, inf in lines)')],
    # C19 a leading dot is stripped from a path (.github -> github)
    "C19": [('        while rel.startswith("./"):\n            rel = rel[2:]\n        if self._elsewhere(rel):\n            return None\n        if self.repo:\n', '        rel = rel.lstrip("./")\n        if self._elsewhere(rel):\n            return None\n        if self.repo:\n')],
    # C20 a file:line inside a quote counts as a citation
    "C20": [('                    for m in FILE_LINE.finditer(prose_txt)] +', '                    for m in FILE_LINE.finditer(block)] +')],
    # C24 only the first citation of a finding is used to judge "near"
    "C24": [('        if _near(h, cited):\n            return rel, h, False', '        if False:\n            return rel, h, False')],
    # C26 a bare `:N` reference is dropped instead of meaning the last named file
    "C26": [('        rel = rel or last', '        rel = rel')],
    # C28 a brief that merely contains the heading text skips the clause again
    "C28": [('    if EVIDENCE_MARKER in body:', '    if "## Evidence, not opinion" in body:')],
    # C29 ROUND.json no longer records whether the evidence clause was on and who set it
    "C29": [('        "evidence_policy": _ev_policy,\n', '')],
    # C25 a cited range is read as its first line only
    "C25": [('        hi = int(b) if b and int(b) >= lo else lo', '        hi = lo')],
    # C21 the summary hides findings with an invented quote
    "C21": [('    if res["flags"].get("struck_quote"):', '    if False:')],
    # C23 stacked quote lines from different places are joined into one, so all are struck
    "C23": [('            out.extend(ln for ln in group if ln.strip())', '            out.append(whole)')],
    # C22 only the first 50 occurrences are searched
    "C22": [('MAX_HITS = 500', 'MAX_HITS = 50')],
    # L31 a blank line leaves a double space a quote can never match across
    "L31": [('        if n:\n            parts.append(n)\n            pos += len(n) + 1', '        parts.append(n)\n        pos += len(n) + 1')],
    # L32 only the first 50 occurrences of a quote are searched
    "L32": [('    while i != -1 and len(found) < 500:', '    while i != -1 and len(found) < 50:')],
    # L33 two debaters answered by the same seat still count as independent consensus
    "L33": [('        if duplicate_seats():\n            outcomes[cid]', '        if False:\n            outcomes[cid]')],
    # L34 an unsupported flip is forgiven when the seat merely holds it next round
    "L34": [('    elif prev.get("changed") and prev.get("supported_change") is False:', '    elif False:')],
    # L35 a position whose own code-checked count or calculation was struck is still evidence
    "L35": [('    if (pos.get("deterministic_check") or {}).get("status") == "struck":\n        why.append("its deterministic check was struck by code")', '    if False:\n        why.append("its deterministic check was struck by code")')],
    # L36 a malformed evidence id in a deterministic check crashes the debate
    "L36": [('        ev = ev_by_id.get(eid) if isinstance(eid, str) else None\n        lit = dc.get("text")\n        if ev is None or not isinstance(lit, str) or len(norm(lit)) < 3:\n            return dict(dc, status="struck", reason="count needs', '        ev = ev_by_id.get(eid)\n        lit = dc.get("text")\n        if ev is None or not isinstance(lit, str) or len(norm(lit)) < 3:\n            return dict(dc, status="struck", reason="count needs')],
    # L37 a stage-1 struck quote is booked against the final (substitute) seat
    "L37": [('                        ledger.append({"at": _now(), "run_id": run_id, "seat": who,', '                        ledger.append({"at": _now(), "run_id": run_id, "seat": label_seat[lbl],')],
    # L38 a damaged decisions file is silently replaced
    "L38": [('        except (OSError, ValueError) as e:\n            raise FrameError(', '        except (OSError, ValueError) as e:\n            dec = {"run_id": rec["run_id"], "decisions": []}\n            if False: raise FrameError(')],
    # L39 an unavailable guard is reported as a refusal
    "L39": [('                    elif not g.get("ok") or g_prov == judge_provider:', '                    elif False:')],
    # L40 a position with no labels counts by default
    "L40": [('    return all(p.get("counts", False) and (verified(p["quotes"]) or _verified_check(p))\n               for p in ps)', '    return all(p.get("counts", True) and (verified(p["quotes"]) or _verified_check(p))\n               for p in ps)')],
    # C27 a resumed seat is analysed from an empty text and its findings file overwritten
    "C27": [('        if _r.get("resumed"):\n            # A kept answer', '        if False:\n            # A kept answer')],
    # ---- v1.2 evidence rule always on (tests/test_evidence_rule_v2_20261219.py)
    # EV1  a search that found its text still verifies the absence
    "EV1": [('    if rec["hits"]:\n        return dict(rec, status="struck"', '    if False:\n        return dict(rec, status="struck"')],
    # EV2  a search reads files outside the repo
    "EV2": [('any(real_inside(p, r) for r in [self.repo] + self.folders if r):', 'True:')],
    # EV3  one verified search of several is enough
    "EV3": [('    search_ok = bool(searches) and all(x["status"] == "verified" for x in searches)', '    search_ok = bool(searches) and any(x["status"] == "verified" for x in searches)')],
    # EV4  an empty "No evidence available:" counts as a declaration
    "EV4": [('            if len(val) >= MIN_DECLARATION and not NO_STEP.match(val):', '            if val:')],
    # EV5  an undeclared opinion is not flagged as a format gap
    "EV5": [('    if opinion == "undeclared":\n        flags.append("format_gap")', '    if False:\n        flags.append("format_gap")')],
    # EV6  the removed --no-evidence-clause is silently accepted
    "EV6": [('    if getattr(a, "no_evidence_clause", False):\n        # (A config', '    if False:\n        # (A config')],
    # EV7  a config "evidence_clause" key is reported as a mere typo
    "EV7": [('        if "evidence_clause" in unknown:', '        if False:')],
    # EV8  ROUND.json loses the evidence policy (same edit as C29, run against the v2 suite)
    "EV8": [('        "evidence_policy": _ev_policy,\n', '')],
    # EV9  the report no longer opens with the policy line
    "EV9": [('    # The report\'s first line: which evidence rule labels this round (always on since 1.2).\n    print(F.policy_line())\n', '')],
    # EV10 a config key can skip the clause (the debate marker read from the config)
    "EV10": [('    if evidence_brief_by == "debate":', '    if evidence_brief_by == "debate" or cfg.get("_evidence_brief_by") == "debate":')],
    # EV11 a search is matched raw, not normalised like a quote
    "EV11": [('    needle = D.norm(m.group(2))', '    needle = m.group(2)')],
    # EV12 findings.json loses the policy
    "EV12": [('    return {"policy": dict(EVIDENCE_POLICY), "findings": out,', '    return {"findings": out,')],
    # EV13 a declaration outranks a verified quote
    "EV13": [('    if ok_quotes:\n        label = QUOTE_VERIFIED', '    if ok_quotes and not decl:\n        label = QUOTE_VERIFIED')],
    # ---- v1.2 evidence rule in debates (tests/test_debate_evidence_v2_20261219.py)
    # DV1  a search that found its text verifies the absence
    "DV1": [('        if got == 0:\n            return dict(dc, status="verified", reason="", counted=0)', '        if True:\n            return dict(dc, status="verified", reason="", counted=0)')],
    # DV2  a proposed command alone is not CHECK-PROPOSED
    "DV2": [('        if dc.get("status") == "proposed":\n            pos["evidence_class"] = "check-proposed"', '        if False:\n            pos["evidence_class"] = "check-proposed"')],
    # DV3  an empty or n/a declaration counts as declared
    "DV3": [('    if len(decl) < MIN_DECLARATION_CHARS or decl.lower() in ("n/a", "none", "-"):\n        decl = ""', '    if False:\n        decl = ""')],
    # DV4  a claim never settles on a verified count or search
    "DV4": [('    return all(p.get("counts", False) and (verified(p["quotes"]) or _verified_check(p))', '    return all(p.get("counts", False) and (verified(p["quotes"]))')],
    # DV5  a verified count or search is not evidence
    "DV5": [('    if vc:\n        vids.add(vc.get("evidence"))', '    if False:\n        vids.add(vc.get("evidence"))')],
    # DV6  the debate report no longer opens with the evidence policy
    "DV6": [('    out = [F.policy_line(), "", "# consult debate report", "",', '    out = ["# consult debate report", "",')],
    # DV7  every opinion is reported as undeclared
    "DV7": [('"declared" if (decl and not vids) else "undeclared"', '"undeclared"')],
    # DV8  the answer's no_evidence is never read
    "DV8": [(',\n               "no_evidence": r.get("no_evidence")}', '}')],
    # a quote wrapped in a code span is the quoted text (2026-12-19): findings, debate
    "QC1": [('            cur_q.append(D.unwrap_code(m.group(1)))', '            cur_q.append(m.group(1))')],
    "QC2": [('    needle = norm(_LINE_PREFIX.sub("", unwrap_code(text)))', '    needle = norm(_LINE_PREFIX.sub("", text))')],
    # shims: stdin inherited byte-exact, arguments a shim cannot pass refused (d-9cbe3e, d-e4802b, d-7a4f60)
    "SA1": [('            cwd, timeout, env, stdin_text="" if stdin_text is None else stdin_text)', '            cwd, timeout, env)')],
    "SA2": [('    bad = shim_unsafe(argv)\n    if bad:', '    bad = None\n    if bad:')],
    "SA3": [(""".bat": '%&^|<>"', ".ps1": '"'}""", """.bat": '%&^|<>"'}""")],
    "SA4": [('            if ch in bad or ch in "\\r\\n" and ext != ".ps1":', '            if ch in bad:')],
    # model_drift --probe-next honours forbidden rules (d-71581f)
    "DF1": [('        if why:\n            probs.append("UNCHECKED %s: not probed -- a forbidden', '        if False:\n            probs.append("UNCHECKED %s: not probed -- a forbidden')],
    # model_drift --scan skip list (d-55e7ad, 2026-12-19): ignored, folder match lost, malformed accepted
    "MS1": [('        found = scan_skills(root, skip)\n', '        found = scan_skills(root)\n')],
    "MS2": [('                or (relroot != "." and _skipped(relroot, skip)):', '                or False:')],
    "MS3": [('    if not isinstance(skip, list) or not all(isinstance(g, str) and g for g in skip):', '    if False:')],
    # ---- v1.1 brief echoed to stderr (tests/test_brief_echo_20261218.py)
    # I1  refusal patterns read the echoed brief again
    "I1": [('    err_own = strip_brief_echo(stderr, source_text, prompt)', '    err_own = stderr')],
    # I2  every stderr line is dropped, the CLI's own refusal included
    "I2": [('    return "\\n".join(ln for ln in stderr.splitlines() if ln.strip() not in ours)', '    return ""')],
    # ---- v1.1 Windows job object (tests/test_job_kill_20261218.py)
    # O1  a timeout falls back to the slow taskkill tree walk
    "O1": [('            if k32.TerminateJobObject(job, 1):', '            if False:')],
    # O2  a child that cannot be resumed is waited on instead of reported
    "O2": [('                return "", "consult: cannot start %s (%s)" % (argv[0], e), 127, False', '                pass')],
    # ---- 1.2 challenge and answer-validation engine (tests/test_challenge_engine_20261219.py)
    # validate_output.py
    # CB1  a byte-order mark / zero-width character stays in the compared text
    "CB1": [('    s = unicodedata.normalize("NFC", s or "")\n'
             '    return "".join(ch for ch in s if unicodedata.category(ch) != "Cf")',
             '    return s or ""')],
    # CB2  one span of the answer satisfies several planted lines again
    "CB2": [('            if all(end <= a or at >= b for a, b in taken):', '            if True:')],
    # CB3  a long answer after a failed exit with no challenge is filed CRASHED again
    "CB3": [('            return finish(UNVERIFIED_EXIT,', '            return finish(CRASHED,')],
    # CB4  a failed exit is decided on stdout before the plan file is read
    "CB4": [('    # THE PLAN-FILE RECOVERY, before the length gate',
             '    if returncode != 0 and out["chars"] < 480:\n'
             '        return finish(CRASHED, "CB4")\n'
             '    # THE PLAN-FILE RECOVERY, before the length gate')],
    # CB5  a link in the plans folder that resolves elsewhere is adopted
    "CB5": [('            if os.path.dirname(os.path.realpath(p)) != plans_real:\n                continue',
             '            if False:\n                continue')],
    # CB6  json-stream takes the longest of the last three, not the last full answer
    "CB6": [('            if full:\n                return full[-1], meta',
             '            if False:\n                return full[-1], meta')],
    # CB7  a cited section, quoted evidence or a table no longer outranks a narration opener
    "CB7": [('    if any(rx.search(stripped) for rx in _POSITIVE_CLAIMS):\n        return False',
             '    if False:\n        return False')],
    # CB8  a cited section, quoted evidence or a table is not structure
    "CB8": [('_WEAK_MARKERS = _WEAK_MARKERS + _POSITIVE_CLAIMS', '_WEAK_MARKERS = _WEAK_MARKERS')],
    # CB9  stderr echoed from the seat's own commands is read for refusals again
    "CB9": [('    err_own = strip_tool_echo(err_own)\n', '')],
    # CB10 codex "model is at capacity" is not named
    "CB10": [('    (CRASHED, r"model is at capacity", "codex exec, model overloaded"),\n', '')],
    # CB11 file:line knows only the old extension list, case-sensitively
    "CB11": [('(?i:py|ts|tsx|js|jsx|json|md|sh|ps1|r|rb|go|rs|java|txt|toml|"\n'
              '                        r"ya?ml|cfg|ini|tex|qmd|rmd|csv|sql|c|cc|cpp|h|hpp|cs|kt|swift|php):',
              '(?:py|ts|tsx|js|jsx|json|md|sh|ps1|R|rb|go|rs|java):')],
    # challenge_analysis.py
    # CB12 the quote analysis keeps invisible characters the gate drops
    "CB12": [('    s = "".join(ch for ch in unicodedata.normalize("NFC", s or "")\n'
              '                if unicodedata.category(ch) != "Cf")',
              '    s = s or ""')],
    # consult.py
    # CB13 a file named for keys, tokens, passwords or credentials is sampled
    "CB13": [('        if any(w in _SECRET_WORDS for w in _name_words(comp)):\n            return "secret"',
              '        if False:\n            return "secret"')],
    # CB14 a licence file is sampled
    "CB14": [('    if base.split(".")[0] in _LICENCE_STEMS or base.startswith(("license", "licence")):\n'
              '        return "licence"',
              '    if False:\n        return "licence"')],
    # CB15 a licence boilerplate line is sampled
    "CB15": [('\n                 and not _BOILERPLATE.search(t_)]', ']')],
    # CB16 a line two files share is sampled
    "CB16": [('where.get(V._norm_quote(t_), 0) < 2', 'True')],
    # CB17 two files with identical content both stay in the pool
    "CB17": [('        if digest in by_digest:\n            continue', '        if False:\n            continue')],
    # CB18 the Verification section no longer says whose step it is
    "CB18": [('"## Verification\\n\\n" + CHALLENGE_PREAMBLE +', '"## Verification\\n\\n" +')],
    # CB19 the planted brief does not name the engine version
    "CB19": [('            "\\nEngine: consult %s\\n\\n" % __version__ +', '')],
    # CB20 a retry's token is the first attempt's
    "CB20": [('    nonce = seat_nonce(round_key, name if attempt == 1 else "attempt:%d:%s" % (attempt, name))',
              '    nonce = seat_nonce(round_key, name)')],
    # CB21 a transient retry keeps the lines the first attempt was shown
    "CB21": [('        fresh = (redraw(attempt + 1, challenge) if redraw else None) or challenge',
              '        fresh = challenge')],
    # CB22 the seat-role retry reuses the declined attempt's token
    "CB22": [('        nonce = seat_nonce(round_key, "role:%d:%s" % (attempt, name))\n', '')],
    # CB23 every seat is labelled full challenge coverage
    "CB23": [('    return "none" if n == 0 else "insufficient" if n == 1 else "full"', '    return "full"')],
    # CB24 ROUND.json drops each seat's exit code
    "CB24": [('("seat", "provider", "display", "verdict", "reason", "rc", "seconds",',
              '("seat", "provider", "display", "verdict", "reason", "seconds",')],
    # CB25 ROUND.json names the scratch brief that is deleted at exit
    "CB25": [('        "brief": kept_brief,\n        "brief_source"', '        "brief": brief_path,\n        "brief_source"')],
    # CB26 an unreadable named path no longer stops the round
    "CB26": [('    _blocked = {n: r["unreadable"] for n, r in read_check.items() if r["unreadable"]}',
              '    _blocked = {}')],
    # CB27 a --restricted argv is trusted to read anywhere when its config says so
    "CB27": [('    if reads == "anywhere" and not restricted:', '    if reads == "anywhere":')],
    # CB28 a seat given the brief by path is not checked for reading it
    "CB28": [('            if seat.get("prompt_mode") != "stdin" and not seat_gets_add_dirs(seat):',
              '            if False:')],
    # CB29 a seat declared workspace-only is credited with the folders it is handed
    "CB29": [('    return bool(seat.get("restricted_add_dirs")) and seat.get("reads") != "workspace"',
              '    return bool(seat.get("restricted_add_dirs"))')],
    # CB30 the lines a retry replaced are not recorded as used
    "CB30": [('                used.setdefault(seat_name, []).extend(', '                (lambda *a: None)(')],
    # ---- 1.2 installers (tests/test_install_hardening_20261219.py); IA1-IA8 and IA16 install.sh, IA9-IA15 install.ps1
    # IA1  the previous copy is not put back when the move into place fails
    "IA1": [('      if [ ! -e "$target" ] && [ ! -L "$target" ] && move_no_merge "$backup/$NAME" "$target"; then',
             '      if false; then')],
    # IA2  the final move may nest the copy inside a folder that appeared
    "IA2": [('  move_no_merge() { mv -T -- "$1" "$2"; }', '  move_no_merge() { mv -- "$1" "$2"; }')],
    # IA3  OpenCode is told to use a copy that was not installed
    "IA3": [('  if [ "$SHARED" -eq 1 ]; then', '  if has claude || has codex; then')],
    # IA4  Python missing exits 0
    "IA4": [('if [ "$py_ok" -eq 0 ]; then exit 3; fi', ':')],
    # IA5  a glob in --agents is expanded against the current folder
    "IA5": [("set -f   # '*' or '?' in --agents", "# '*' or '?' in --agents")],
    # IA6  agent names are case-sensitive again
    "IA6": [("  a=\"$(printf '%s' \"$a\" | tr '[:upper:]' '[:lower:]')\"", '  :')],
    # IA7  a relative --home stays relative in SKILL_DIR
    "IA7": [('  *) HOME_DIR="$PWD/$HOME_DIR" ;;', '  *) ;;')],
    # IA8  a dangling link at the target reads as "appeared while installing"
    "IA8": [('  if [ -e "$target" ] || [ -L "$target" ]; then   # a dangling link',
             '  if [ -e "$target" ]; then   # a dangling link')],
    # IA9  install.ps1 does not put the previous copy back
    "IA9": [('                try { [System.IO.Directory]::Move($moved, $target); $back = $true } catch { }',
             '                $back = $false')],
    # IA10 install.ps1 aborts when the backup name is taken between check and create
    "IA10": [('                $tries++\n', '                throw\n')],
    # IA11 install.ps1 tells OpenCode to use a copy that was not installed
    "IA11": [('    if ($shared) {', "    if (($Agents -contains 'claude') -or ($Agents -contains 'codex')) {")],
    # IA12 install.ps1 exits 0 without Python
    "IA12": [('if (-not $pyOk) { exit 3 }', '')],
    # IA13 install.ps1 splits agent names on commas only
    "IA13": [("$_ -split '[,\\s]+'", "$_ -split ','")],
    # IA14 install.ps1 records a relative -HomeDir as given
    "IA14": [('    $HomeDir = Join-Path (Get-Location -PSProvider FileSystem).ProviderPath $HomeDir',
              '    $HomeDir = $HomeDir')],
    # IA15 install.ps1 ignores hidden files and empty folders when comparing
    "IA15": [('    $items = Get-ChildItem -LiteralPath $dir -Recurse -Force |',
              '    $items = Get-ChildItem -LiteralPath $dir -Recurse -File |')],
    # IA16 install.sh hides why the move into place failed
    "IA16": [('${why:-unknown error}', 'unknown error')],
    # ---- 1.2 launchers and tree kill (tests/test_launch_kill_20261219.py); LA1-LA6 consult.py, LA7-LA9 model_drift.py
    # LA1  the one launcher no longer routes shims through PowerShell
    "LA1": [('    if needs_powershell(argv[0]):\n        if stdin_text is None:',
             '    if False:\n        if stdin_text is None:')],
    # LA2  auth status hands a shim straight to the OS again
    "LA2": [('    out, err, rc, to = launch_seat([binpath, "auth", "status"], tempfile.gettempdir(), 60, env)',
             '    out, err, rc, to = _run_bash_seat([binpath, "auth", "status"], tempfile.gettempdir(), 60, env, stdin_text="")')],
    # LA3  pipes are read to EOF in one call: a pipe that never closes keeps nothing
    "LA3": [('    read = getattr(stream, "read1", None) or stream.read',
             '    read = lambda n: stream.read()  # noqa: E731')],
    # LA4  a job termination is taken as complete without asking the job
    "LA4": [('                deadline = time.monotonic() + 3\n', '                return []\n')],
    # LA5  the taskkill fallback takes no handles to the descendants first
    "LA5": [('            handles = _win_descendants(proc)', '            handles = []')],
    # LA6  processes left running after a kill are not reported
    "LA6": [('        if left:\n            note +=', '        if False:\n            note +=')],
    # LA7  a caller-supplied drift runner skips the consent check
    "LA7": [('    may_contact = consented or consult.consented',
             '    may_contact = consented or (consult.consented if runner is None else (lambda c, n: True))')],
    # LA8  the drift probe resolves codex on its own again
    "LA8": [('            exe, _how = consult.seat_binary(cfg, n)',
             '            exe = __import__("shutil").which(s_["cli"])')],
    # LA9  the drift probe starts codex without the shim launcher
    "LA9": [('        out, err, rc, timed_out = consult.launch_seat(',
             '        out, err, rc, timed_out = consult._run_bash_seat(')],
    # ---- 1.2 debt batch C: consent, resume, round state, settings guard
    #      (tests/test_round_state_20261219.py)
    # RS1 answers are written straight into --out-dir again, where running peers read them
    "RS1": [("        if not stage:\n            return O.put(out_dir, name, text)",
             "        if True:\n            return O.put(out_dir, name, text)")],
    # RS2 staged answers are never published when the run ends
    "RS2": [("        # The run is over, however it ended: its answers become readable now.\n"
             "        _publish_staged(_stage, out_dir, _rid_files)",
             "        pass")],
    # RS3 a resume does not look for answers a killed run left staged
    "RS3": [("        _publish_staged(_stage, out_dir, _rid_files)      # answers a killed run left staged",
             "        pass")],
    # RS4 a killed run's staged answers are published into the NEXT round, not archived
    "RS4": [("        # A killed earlier run's staged answers belong to the round being archived.\n"
             "        _publish_staged(_stage, out_dir)\n",
             "")],
    # RS5 the answer key's folder inside a folder the seats read goes unsaid
    "RS5": [("    hit = [d for d in roots if _real_inside(STATE_DIR, d)]", "    hit = []")],
    # RS6 --yes approves only the first set of seats a round needs
    "RS6": [("            if not yes or not new:\n                raise",
             "            if not yes or not new or approved:\n                raise")],
    # RS7 run_round leaves the helpers on whatever config was active (none, for a library)
    "RS7": [("    print(F.policy_line())\n    _activate(cfg)\n", "    print(F.policy_line())\n")],
    # RS8 dispatch's PWD rule reads no policy (both halves: dispatch also activates its cfg)
    "RS8": [('    stripped = {k.upper() for k in env_policy(cfg)["strip"]} | {',
             '    stripped = {k.upper() for k in env_policy(None)["strip"]} | {'),
            ("    _activate(cfg)\n    # ONE ENVIRONMENT, CHECKED AND LAUNCHED", "    # ONE ENVIRONMENT, CHECKED AND LAUNCHED")],
    # RS9 the probe's PWD rule reads no policy (both halves, as RS8)
    "RS9": [('    stripped = {k.upper() for k in env_policy(cfg)["strip"]} | {',
             '    stripped = {k.upper() for k in env_policy(None)["strip"]} | {'),
            ("    _activate(cfg)\n    # A probe is contact", "    # A probe is contact")],
    # RS10 dispatch launches with an environment built after the consent check
    "RS10": [("    env = env_for_cwd(seat, env0, cwd, cfg)",
              "    env = env_for_cwd(seat, build_env(seat, cfg), cwd, cfg)")],
    # RS11 dispatch checks consent against an environment of its own, not the one it launches
    "RS11": [("    if not consented(cfg, name, env=env0):", "    if not consented(cfg, name):")],
    # RS12 the probe rebuilds its environment after the consent check
    "RS12": [('    if not consented(cfg, name, env=env):\n        raise ConsentNeeded([name], [seat], "(not started)")\n',
              '    if not consented(cfg, name, env=env):\n        raise ConsentNeeded([name], [seat], "(not started)")\n    env = build_env(seat, cfg)\n')],
    # RS13 a dropped substitute is requeued by its own name, not the request it answered
    "RS13": [('            _for = done[n].get("substituted_for") or n', '            _for = n')],
    # RS14 with no explicit request, a requeue replaces the default roster instead of adding to it
    "RS14": [("            requested = list(requested or _default_request(cfg))",
              "            requested = list(requested or [])")],
    # RS15 a substitute now asked for by name keeps answering the old request
    "RS15": [('        if _r.get("verdict") == V.OK and _for and _for != _n and _n in _named_now:',
              "        if False:")],
    # RS16 reconciliation reads the key hash in a second read
    "RS16": [('    _fresh_key = _fresh_data.get("nonce_sha256") if isinstance(_fresh_data, dict) else None',
              '    _fresh_key = _read_json(os.path.join(out_dir, CHECKPOINT), {}).get("nonce_sha256")')],
    # RS17 Ctrl-C re-raises without waiting for a worker writing an answer
    "RS17": [("                        while t.is_alive() and time.monotonic() < _deadline:",
              "                        while False:")],
    # RS18 the previous round is archived before consent and the read preflight
    "RS18": [("    named = set()\n    if not resume:\n        with io.open(brief_path",
              "    named = set()\n    if not resume:\n        clear_round_dir(out_dir)\n        with io.open(brief_path")],
    # RS19 Codex settings of an untrusted folder are refused
    "RS19": [('        if level == "trusted":\n            layers.append(d)', "        if True:\n            layers.append(d)")],
    # RS20 Codex settings above the project root are refused
    "RS20": [("    chain = chain[:root + 1]\n", "")],
    # RS21 OpenCode settings in and above the home folder are missed
    "RS21": [("        return [os.path.join(d, n) for d in _ancestors(start) for n in names",
              "        return [os.path.join(d, n) for d in _ancestors(start)[:2] for n in names")],
    # RS22 a .opencode folder holding only the installed binary is refused
    "RS22": [('        return any(e not in own for e in os.listdir(path))', "        return True")],
    # RS23 the probe is sent under a settings file above its scratch folder
    "RS23": [("        _pc = project_config_files(seat, cwd, env)\n        if _pc:\n            shutil",
              "        _pc = []\n        if _pc:\n            shutil")],
    # RS24 without a TOML reader, a top-level key of an own table asks again
    "RS24": [("            if k and (k.group(1) or k.group(2) or k.group(3)) in _CODEX_OWN_TABLES:\n                continue",
              "            if False:\n                continue")],
    # ---- 1.2 owner decisions and explicit effort (tests/test_owner_decisions_20261219.py)
    # OD1 a seat may skip one of three planted files again ("at least two files")
    "OD1": [('            ch.get("files_matched", 0) < ch.get("files", 1))):',
             '            ch.get("files", 1) >= 2 and ch.get("files_matched", 0) < 2)):')],
    # OD2 a stdin seat's token is read as proof the brief was opened
    "OD2": [('    if nonce and (seat or {}).get("prompt_mode") == "stdin":', "    if False:")],
    # OD3 three lines for any number of named files
    "OD3": [("    return min(max(CHALLENGE_COUNT, n), CHALLENGE_MAX)", "    return CHALLENGE_COUNT")],
    # OD4 run exits 0 with a named file unchecked
    "OD4": [('"not checked (exit 6; the answer is kept)" % ", ".join(_unchecked))\n            return 6',
             '"not checked (exit 6; the answer is kept)" % ", ".join(_unchecked))\n            return 0')],
    # OD5 a round exits 0 with a named file unchecked
    "OD5": [('        if manifest.get("named_not_checked"):', "        if False:")],
    # OD6 a preapproved seat runs wherever its name now points
    "OD6": [("    if preapproved and not isinstance(rec, dict):",
             "    if preapproved:\n        return True\n    if preapproved and not isinstance(rec, dict):")],
    # OD7 a seat with no stated effort runs at the tool's default
    "OD7": [("    miss = missing_effort(cfg, names, cli_spec=spec)", "    miss = []")],
    # OD8 the stale Codex level list (minimal, no max)
    "OD8": [('                 "codex": ("low", "medium", "high", "xhigh", "max")}',
             '                 "codex": ("minimal", "low", "medium", "high", "xhigh")}')],
    # OD9 a substitute runs at no stated effort
    "OD9": [('        for k in (name, stands_in_for, "*"):', '        for k in (name, "*"):')],
    # OD10 Codex reporting another level goes unremarked
    "OD10": [('            res["effort_warning"] = ("asked for effort %s, the tool reports %s"',
              '            res["_effort_unsaid"] = ("asked for effort %s, the tool reports %s"')],
    # OD11 a bare --effort overrides the judge's own level
    "OD11": [('    if ov.get(name) or ov.get(stands_in_for):', "    if False:")],
    # --- 2026-12-20: cross-model review of 1.2 (tests/test_review_r1_20261220.py)
    'RV1': [('_graded.get(_e["seat"], challenges.get(_e["seat"])))})', 'challenges.get(_e["seat"]))})')],
    'RV2': [('r.get("challenge_used", challenge))', 'challenge)')],
    'RV3': [('"served_banner": served_by_banner(raw["stderr"])})', '"served_banner": served_by_banner(raw["stderr"][-2000:])})')],
    'RV4': [('    names = list(dcfg["debaters"]) + ([dcfg["guard_judge"]] if dcfg.get("guard_judge") else [])', '    names = list(dcfg["debaters"])')],
    'RV5': [('    if not named:\n        return None\n    return ("%s names the judge seat', '    return None\n    return ("%s names the judge seat')],
    'RV6': [('            out.add(os.path.abspath(p_).replace("\\\\", "/"))', '            pass')],
    'RV7': [(' and (not repo or _inside(p_, repo)))', ')')],
    'RV8': [('        if k != "*" and (resolve_alias(cfg, k) or k) not in cfg["seats"]:', '        if False:')],
    'RV9': [('if not str(k).startswith("_")), "config \'effort\'")', 'if False), "config \'effort\'")')],
    'RV10': [('{((resolve_alias(cfg, k) if k != "*" else None) or k): v', '{k: v')],
    # --- 2026-12-22: 1.2.1 (tests/test_student_conditions, test_findings_layouts, test_small_debts)
    "SC1": [('        name_project_folder(planted, repo or os.getcwd())', '        pass')],
    "SC2": [('    avoid_caller_model(cfg, caller_model)\n    cfg["_effort_spec"]', '    cfg["_effort_spec"]')],
    "SC3": [('            for key in ("argv", "probe_argv"):\n                seat[key]', '            for key in ("argv",):\n                seat[key]')],
    "SC4": [('    print("consult: STOP AND ASK THE USER. Only', '    print("consult: Only')],
    "SC5": [('seat_names and any(same_model(m, mine) for m in _listed_models(cfg)) and all(', 'seat_names and all(')],
    "FL1": [('(_is_numbered(ln) or ITEM_ONE.match(ln))\n', '_is_numbered(ln)\n')],
    "FL2": [('    if res.get("unrecognised"):', '    if False:')],
    "FL3": [('and not says_zero(text, planted))', 'and True)')],
    # --- 2026-12-22: cross-model review of 1.2.1 (tests/test_review_r1_20261222.py)
    "RW1": [('and not says_zero(text, planted))', 'and FILE_LINE.search(text) and not says_zero(text, planted))')],
    "RW2": [('    if start is None:\n        return lines', '    if True:\n        return lines')],
    "RW3": [('                return cur is None or _other_finding(fl, i, cur)', '                return cur is None')],
    "RW4": [('r"(?:\\([^()\\n]{1,40}\\)|', 'r"(?:')],
    "RW5": [('             if not inf and not QUOTE_LINE.match(ln)]', '             if not QUOTE_LINE.match(ln)]')],
    "RW6": [('            if not forbidden_seat_reason(cfg, name):\n                break', '            break')],
    "RW7": [('            seat.update(was)', '            pass')],
    "RW8": [('name_project_folder(planted, repo or os.getcwd())', 'repo and name_project_folder(planted, repo)')],
    "RW9": [('                  and r["model"] != seat_model(cfg["seats"][n])]', '                  and False]')],
    "RW10": [('                if rec.get("fingerprint") != consent_fingerprint(cfg["seats"].get(n), cfg):', '                if False:')],
    "RW11": [('        if not lock.held:\n            raise ConsentFileBusy', '        if False:\n            raise ConsentFileBusy')],
    "RW12": [('            if not lock.held:\n                return got', '            if False:\n                return got')],
    "RW13": [('    if subs:\n        print("consult: --yes would', '    if False:\n        print("consult: --yes would')],
    "RW14": [('                                  "cli_version": _versions.get(entry["seat"])}\n                    write_seat_result', '                                  }\n                    write_seat_result')],
    "RW15": [('or p.get("verdict") == "SKIPPED_EFFORT":\n            continue', 'or False:\n            continue')],
    "RW16": [('if rc == 0 and not late else None', 'if rc == 0 else None')],
    # ---- review round 2 of 1.2.1 (Fable and Sonnet, 2026-12-22)
    "RX1": [('    out = _copied(lines, planted)\n', '    out = set()\n')],
    "RX2": [('if not inf and VERIFICATION.match(ln)), None)', 'if VERIFICATION.match(ln)), None)')],
    "RX3": [('and not QUOTE_LINE.match(lines[i]) or (', 'or (')],
    "RX4": [('        HEADING.match(lines[j]) or BOLD_HEAD.match(lines[j]))), len(lines))', '        HEADING.match(lines[j]))), len(lines))')],
    "RX5": [('PROOF_TOKEN.search(ln)', 'False')],
    "RX6": [('    if word in before:', '    if False:')],
    "RX7": [('    if fl[i][0][:1].isspace() or word == "issue" or HEADING.match(cur[0]) or fl[i - 1][0].strip():', '    if False:')],
    "RX8": [('            and a[1] <= b[2] and b[1] <= a[2])', '            and a[1:] == b[1:])')],
    "RX9": [('a[0] == b[0] or a[0].endswith("/" + b[0]) or b[0].endswith("/" + a[0])', 'a[0] == b[0]')],
    "RX10": [('        here = _places(ln)\n', '        pass\n')],
    "RX11": [('    steps = _numbered_steps(fl)', '    steps = set()')],
    "RX12": [('first = number == 1 if armed and', 'first = True if armed and')],
    "RX13": [('    return bool(ITEM_NUM.match(ln) or ITEM_NAMED.match(ln))', '    return bool(ITEM_NUM.match(ln))')],
    "RX14": [(' or FINDING_SIGN.search(said) or', ' or')],
    "RX15": [('    if SEVERITY_LINE.search(said) or', '    if')],
    "RX16": [('            under, part = whole and not topic, bool(topic)', '            under, part = whole, False')],
    "RX17": [('        elif not zero and LABEL_ONLY.match(ln):', '        elif False:')],
    "RX18": [('(under and ZERO_ALONE.match(ln))', 'ZERO_ALONE.match(ln)')],
    "RX19": [('        if ln.strip() and not HEADING.match(ln):\n            under = False', '        if False:\n            under = False')],
    "RX20": [('    key = re.sub(r"[\\s_()]+", "-", (value or "").strip().lower().split("/")[-1]).strip("-")', '    key = (value or "").strip().lower().split("/")[-1]')],
    "RX21": [('    return re.sub(r"[-:](?:20\\d{6}|latest)$", "", re.sub(r"[-:]free$", "", key))', '    return re.sub(r"[-:]free$", "", key)')],
    "RX22": [('            seat_model(cfg["seats"].get(n)) for n in seat_names):', '            True for n in seat_names):')],
    "RX23": [('("consult does not list the model %r" % given if given else "pass --caller")', '"pass --caller"')],
    "RX24": [('"unrecognised": bool(ev.get("unrecognised")),', '"unrecognised": False,')],
    "RX25": [('(cfg.get("_caller") or {}).get("model") or None,', 'None,')],
    "RX26": [('                c["text"] for c in _graded.get(_r["seat"], challenges.get(_r["seat"])) or []])', '                ])')],
    "RX27": [('                c["text"] for c in r.get("challenge_used", challenge) or []])', '                ])')],
    "RX28": [('        if p.get("verdict") == "SKIPPED_EFFORT":\n            print(', '        if False:\n            print(')],
    "RX29": [('                if lock.held:       # else it is pinned on the next use', '                if True:       # else it is pinned on the next use')],
    "RX30": [('        if self._stale(self.path):\n            _quiet_unlink(self.path)', '        if True:\n            _quiet_unlink(self.path)')],
    "RX31": [('                if self._mine():        # else', '                if True:        # else')],
    "RX32": [('                if time.time() - denied > 2.0:', '                if True:')],
    "RX33": [('                if time.time() - denied > 2.0:', '                if False:')],
    "RX34": [("-match '[^\\S ][ .]*$'", "-match '[^\\S ]$'")],
    # ---- review round 3 of 1.2.1 (Fable, Sonnet and Opus, 2026-12-22)
    "RY1": [('_MARK = r"[-*_#` \\t]*"', '_MARK = r"[ \\t]*(?:[-*_#`]+[ \\t]*)*"')],
    "RY2": [(' or CONTRAST.search(said):', ':')],
    "RY3": [('             if not inf and not QUOTE_LINE.match(ln)]', '             if not inf]')],
    "RY4": [(' and not any(_SEVERITY.match(w) for w in other)', '')],
    "RY5": [('    if stop < len(lines) and FINDINGS_HEAD', '    if False and FINDINGS_HEAD')],
    "RY6": [('and not ((blank or FILE_LINE.search(ln)) and item and number > item))):', 'and not False)):')],
    "RY7": [(' or HEADING.match(cur[0]) or fl[i - 1][0].strip():', ' or fl[i - 1][0].strip():')],
    "RY8": [(' or HEADING.match(cur[0]) or fl[i - 1][0].strip():', ' or HEADING.match(cur[0]):')],
    "RY9": [(' and not WHOLE_HEAD.match(ln)', '')],
    "RY10": [('armed = armed if armed in (":", ".") else None', 'armed = armed if armed == "." else None')],
    "RY11": [('(a == b or any(x.endswith(sep + y) for x, y in ((a, b), (b, a)) for sep in "-.:"))', 'a == b')],
    "RY12": [('                denied = None\n', '                pass\n')],
    "RY13": [('        return self.fd is not None and self._mine()', '        return self.fd is not None')],
    "RY14": [('            _md = os.path.join(out_dir, os.path.basename(_r.get("file") or _md))', '            pass')],
    "RY15": [('\\s*(?:$|\\.(?!\\d)|[;,!', '\\s*(?:$|\\.|[;,!')],
    # ---- review round 4 of 1.2.1 (Fable and Sonnet, 2026-12-22)
    "RZ1": [('    if at is not None and any(', '    if False and any(')],
    "RZ2": [('    out |= more\n', '')],
    "RZ3": [('not fl[j][1] and _is_numbered(lines[j]) and not _names_a_line(lines[j], 0)\n', 'False\n')],
    "RZ4": [('            if not topic or level <= topic:', '            if True:')],
    "RZ5": [('            under = not topic and bool(', '            under = bool(')],
    "RZ6": [('            if found and part:\n                return False        #', '            if False:\n                return False        #')],
    "RZ7": [('        if ZERO_PLAIN.match(ln):', '        if False:')],
    "RZ8": [('\\((?:numbered|none|total|\\d{1,3})\\)', '\\([^()\\n]{1,40}\\)')],
    "RZ9": [('        return bool(here and ONE_PART.match(', '        return bool(here or ONE_PART.match(')],
    "RZ10": [('(blank or FILE_LINE.search(ln)) and item', 'blank and item')],
    "RZ11": [('return _RUNS.sub(lambda m: m.group(1) or m.group(2), text or "").splitlines()', 'return (text or "").splitlines()')],
    "RZ12": [('            if not _text.strip():\n                continue', '            if True:\n                continue')],
    # ---- review round 5 of 1.2.1 (Fable, Sonnet and Sol, 2026-12-22)
    "RU1": [('(asked or not A_PLACE.search(said))', '(True or not A_PLACE.search(said))')],
    "RU2": [('                          r"[(\\[](?-i:CRITICAL|HIGH|MEDIUM|MED|LOW)[)\\]]|"\n', '')],
    "RU3": [('            if found and part:\n                return False\n            continue', '            continue')],
    "RU4": [('                    inside and _names_a_line(tail, 0)):', '                    False):')],
    "RU5": [('(check and item and indent > left) or (', 'False or (')],
    "RU6": [('armed if armed in (":", ".") else None', 'armed if armed == ":" else None')],
    "RU7": [('armed and not (blank and armed == ".") else', 'armed else')],
    "RU8": [('        if start < j < stop and _names_a_line(lines[j], 0):', '        if False:')],
    "RU9": [('re.sub(r"#?\\bL\\d+", "", lead, flags=re.I)', 'lead')],
    "RU10": [('    if not lock.held or not _written(', '    if not _written(')],
    "RU11": [('    if not lock.held or not _written(CONSENT_PATH, data):', '    if not lock.held or (_written(CONSENT_PATH, data) and False):')],
    "RU12": [('        pass\n    return False\n\n\n# The configuration in force', '        pass\n    return True\n\n\n# The configuration in force')],
    "RU13": [('-+[ \\t]|\\([^()\\n]*\\)[*_`. \\t]*$)|(?:no|0|zero)', '-+[ \\t]|\\()|(?:no|0|zero)')],
    "RU14": [('         r"\\([^()\\n]*\\)[*_`. \\t]*$))")', '         r"\\())")')],
    "RU15": [('r"((?:[^\\w\\n]|_){200})(?:[^\\w\\n]|_)+|', 'r"([^\\S\\n]{200})[^\\S\\n]+|')],
    "RU16": [('|(\\S{2000})\\S+")', '|(\\S{200000})\\S+")')],
    # ---- review round 6 of 1.2.1 (Fable, Sonnet and Sol, 2026-12-22)
    "RT1": [('and item and number > item))', 'and item and number == item + 1))')],
    "RT2": [('number == step + 1 and indent >= at', 'number == step + 1')],
    "RT3": [('item and indent > left)', 'item and indent > 0)')],
    "RT4": [('            one = True  ', '            one = False  ')],
    "RT5": [('            if not re.search(r"[(\\u2013\\u2014]|0\\W*-", ln):', '            if True:')],
    "RT6": [("(?:(?:not|n't)[ \\t]+hold|", '(?:')],
    "RT7": [('    except OSError:\n        return False\n\n\ndef _write_consent', '    except KeyError:\n        return False\n\n\ndef _write_consent')],
    "RT8": [('((?:[^\\w\\n]|_){200})(?:[^\\w\\n]|_)+', '([^\\w\\n]{200})[^\\w\\n]+')],
    "RT9": [('inside and _names_a_line(tail, 0)', 'inside and _names_a_line(tail)')],
    # ---- the backstop for a lost finding (2026-12-22)
    "BS1": [('        out += _merged(b)\n', '')],
    "BS2": [('        elif _claims(ln):\n', '        elif False:\n')],
    "BS3": [('    proof = _proof_lines(lines, planted)', '    proof = set()')],
    "BS4": [('    elif graded or declared is None and res.get("unplaced"):', '    elif False:')],
    "BS5": [('"unplaced": len(ev.get("unplaced") or [])', '"unplaced": 0')],
    "BS6": [(' or _is_numbered(ln) or FINDING_SAID.match(ln)\n', '\n')],
    "BS7": [('int(m.group(1)) == after and indent <= left', 'False')],
    "BS8": [('ANY_PLACE.search(ln) or ', '')],
    "BS9": [(' or SEARCHED.match(ln) or NO_EVIDENCE.match(ln))', ' or SEARCHED.match(ln))')],
    "BS10": [('                or grade and (graded or above) and indent <= left\n', '')],
    "BS11": [('                or opens or start and', '                or start and')],
    "BS12": [('fence[0] == mark[0] and len(fence) >= len(mark)', 'fence[0] == mark[0]')],
    "BS13": [('ANY_SEVERITY.search(ln) or _is_numbered', '_is_numbered')],
    "BS14": [('                or ln.lstrip().startswith("|") and (new or ANY_SEVERITY.search(ln))\n', '')],
    "BS15": [('here and len(seen) < MAX_SEEN and not any(', 'here and not any(')],
    "BS16": [('not _names_a_line(ln, 0) and not _is_field(ln) and (', '(')],
    "BS17": [('    if declared is not None and declared != res["total"]:', '    if False:')],
    "BS18": [('    elif graded or declared is None and res.get("unplaced"):', '    elif res.get("unplaced"):')],
    "BS19": [('"declared": ev.get("declared"), "unplaced"', '"declared": None, "unplaced"')],
    "BS20": [(' if declared else ""))', ' if False else ""))')],
    "BS21": [(' or re.match(r"[-*][ \\t]", ln))\n', ')\n')],
    "BS22": [(' or start and re.match(r"[-*#]|__", ln.lstrip()) and not grade and ANY_SEVERITY.search(ln)\n', '\n')],
    "BS23": [('"" if DECLARED.match(ln) and not HEADING.match(ln) else ln', 'ln')],
    "BS24": [('    elif graded or declared is None and', '    elif declared is None and')],
    "BS25": [('"" if DECLARED.match(ln) and not HEADING.match(ln) else ln', '"" if DECLARED.match(ln) else ln')],
    "BS26": [('    return re.sub(r"(?<=\\S)[^\\S\\n]{2,}", " ", ln)', '    return ln')],
    "BS27": [('    elif declared is not None and res.get("outside"):', '    elif False:')],
    "BS28": [('        if head and not _is_numbered(ln) and not ONLY_SEVERITY.match(ln):', '        if head and not _is_numbered(ln):')],
    "BS29": [('away < len(blocks) and (HEADING.match(ln) or LABEL_ONLY.match(ln))', 'False')],
    "BS30": [('away < len(blocks) and (HEADING.match(ln) or LABEL_ONLY.match(ln))', 'HEADING.match(ln)')],
    "BS31": [('        return bool(re.match(r"\\s*(?:[-*+|#]|__)", ln)) or _claims(ln)', '        return True')],
    "BS32": [('        if not re.search(r"[^\\W\\d]", ln) or DECLARED', '        if DECLARED')],
    "BS33": [('            if _is_numbered(after):', '            if True:')],
    "BS34": [('            if _is_numbered(after):', '            if False:')],
    "BS35": [('        if NONE_HERE.match(ln):', '        if False:')],
    "BS36": [('            if level is None or mine <= (2 if level == 7 else level):', '            if True:')],
    "BS37": [('[ \\t]+(?=\\w+[^A-Za-z\\n]*$))?"', '[ \\t]+)?"')],
    "SD1": [('                    rec["cli_history"] = (', '                    rec["_dropped"] = (')],
    "SD2": [('(not now or rec.get("cli_version") == now) and (', '(rec.get("cli_version") == now) and ('), ('                if not now or was == now:', '                if was == now:')],
    "SD3": [('            if old.get("cli") == seat.get("cli"):', '            if False:')],
    "SD4": [('m = _VERSION.search(out or "") if rc == 0 and not late else None', 'm = _VERSION.search(out or "")')],
    "SD5": [('                    results[idx]["cli_version"] = _versions.get(entry["seat"])\n', '')],
    "SD6": [('                    if _lvl:\n                        effort_argv(cfg["seats"][cand], cand, level=_lvl)', '                    pass')],
    "SD7": [('    if out and repo:\n        read =', '    if False:\n        read =')],
    "SD8": [('''$HomeDir.TrimEnd('\\', '/') -match''', '$false -and $HomeDir -match')],
    # ---- 1.2.2: the five audit faults (2026-12-23)
    "OF1": [('    dest, stragglers, others = O.clear(out_dir, keep)', '    dest, stragglers = O.archive(out_dir, [n for n in os.listdir(out_dir) if not n.startswith("_archive") and n not in set(keep or ())])\n    others = []')],
    "OF2": [('    refuse_foreign(out_dir, _is_round_output(cfg), original_brief)\n', '')],
    "OF3": [('            why = None if key else "consult did not write the %s that is there" % name', '            why = None')],
    "OF4": [('            if key and (changed or run is not None and', '            if key and (run is not None and')],
    "OF5": [('changed or run is not None and files[key].get("run") != run', 'changed')],
    "OF6": [('                if left:\n                    why =', '                if False:\n                    why =')],
    "OF7": [('        files[name] = {"sha256": hashlib.sha256(data).hexdigest(), "run": run}\n        _save(out_dir, files)\n        replace(path, data)', '        replace(path, data)\n        files[name] = {"sha256": hashlib.sha256(data).hexdigest(), "run": run}\n        _save(out_dir, files)')],
    "OF8": [('            or n == JOURNAL and _recorded(out_dir) is None]', '            ]')],
    "OF9": [('    if _recorded(out_dir) is None:\n        raise NotOurs(out_dir, [JOURNAL])\n', '')],
    "OF10": [('            refuse_foreign(a.out_dir, lambda n: n.lower() in _mine)\n', '            pass\n')],
    "OF11": [('        refuse_foreign(a.out_dir, lambda n: n.lower() == "stage1-brief.md" if a.dry_run\n                       else bool(D.OUTPUT_NAME.match(n)))\n', '        pass\n')],
    "OF12": [('            while os.path.lexists(old):', '            while False:')],
    "OF13": [('        _kept, _ = O.archive(a.out_dir, _before)', '        _kept = [os.remove(os.path.join(a.out_dir, n)) for n in _before] and None')],
    "OF14": [('        _rid_files = _read_json(os.path.join(out_dir, CHECKPOINT), {}, update=True).get("run") or _rid', '        _rid_files = _rid')],
    "DS1": [('            "REDIRECTED, see the next line" if away else _login(seat, cfg)))', '            _login(seat, cfg)))')],
    "DS2": [('        if away:\n            lines.append("      NOT sent', '        if False:\n            lines.append("      NOT sent')],
    "DS3": [('        return host + (":%d" % u.port if u.port else "") if', '        return url if')],
    "DS4": [('        files = [("its settings file %s" % p, _read_text(p)) for p in user_config_routing(seat, env)]', '        files = []')],
    "DS5": [('    if tool not in _OWN_HOSTS:\n', '    if False:\n')],
    "DS6": [('    if not (isinstance(rec, dict) and rec.get("disclosed") == DISCLOSURE_VERSION) and any(', '    if False and any(')],
    "DS7": [('                    print(disclosure(cfg, ask, e.out_dir, e.extra_dirs))\n', '')],
    "DS8": [('    if keys:\n        return "with the key in', '    if False:\n        return "with the key in')],
    "DS9": [('    p = shutil.which(name)\n    if not p or os.path.dirname(name):', '    p = shutil.which(name)\n    if True:')],
    "DS10": [('        elif _routes(seat, cfg)[1]:', '        elif False:')],
    "DS11": [('    if proxies:\n        lines.append(', '    if False:\n        lines.append(')],
    "DS12": [('                    if old_at and re.sub(', '                    if False and re.sub(')],
    "DS13": [('        env.setdefault("NoDefaultCurrentDirectoryInExePath", "1")', '        pass')],
    "DS14": [('    if provider and provider != "openai":', '    if False:')],
    "NR1": [('        if empty:\n            # THE REVIEW MAY', '        if False:\n            # THE REVIEW MAY')],
    "NR2": [('    if empty:\n        return finish(EMPTY, "no review: " + empty)\n\n    out["proof"]', '    if False:\n        return finish(EMPTY, "no review: " + empty)\n\n    out["proof"]')],
    "NR3": [('            if not (pf and nonce.lower() in (body or "").lower()):', '            if True:')],
    "NR4": [(' or _PROOF_TALK.match(ln)):', '):')],
    "NR5": [('(echoed if ln in src else out).append', 'out.append')],
    "NR6": [('    if _ALL_CLEAR.search(own): ', '    if _ALL_CLEAR.search(text or ""): ')],
    "NR7": [('all(_only_narrates(p) for p in said)', '_only_narrates(own)')],
    "NR8": [('all(_only_narrates(p) for p in said)', 'False')],
    "NR9": [('        if raw.startswith("--- recovered from plan file "):\n            continue\n', '')],
    "PS1": [('            if os.path.isfile(p) and real_inside(p, self.repo):', '            if os.path.isfile(p):')],
    "PS2": [('        if p and os.path.isdir(p) and any(real_inside(p, r) for r in [self.repo] + self.folders if r):', '        if p and os.path.isdir(p):')],
    "PS3": [('((?:(?<![A-Za-z0-9_.])[A-Za-z]:)?[\\\\/]{0,2}[\\w.]', '([\\w.]')],
    "PS4": [(':(?![\\\\/])|;)', ':|;)')],
    "PS5": [('        if not rel.startswith("//"):\n            return False', '        if True:\n            return False')],
    "PS6": [('                        and not any(real_inside(x, p) for x in wide)]', '                        ]')],
    "PS7": [('    if skipped:\n        # NOT FOUND', '    if False:\n        # NOT FOUND')],
    "PS8": [('    if raw.startswith(_PACKED):', '    if False:')],
    "PS9": [('    raw = raw.replace(b"\\0", b"")\n', '')],
    "PS10": [('        for full, why in self._listed(p) or self._walked(p):', '        for full, why in self._walked(p):')],
    "PS11": [('                if first in names or re.match(r"_archive-\\d\\d\\d?$", first):', '                if False:')],
    "PS12": [('                        yield full, "a link to a folder elsewhere"', '                        pass')],
    "PS13": [('    elif repro or any(x["status"] == "incomplete" for x in searches):', '    elif repro:')],
    "PS14": [('        files = [f for f in files if os.path.normcase(os.path.realpath(f)) in real]\n', '')],
    "PS15": [('    files = [f for f in files if _real_inside(f, repo)\n             and not', '    files = [f for f in files if not')],
    "PS16": [('    if res.get("ignored") and c[SEARCH_VERIFIED]:', '    if False:')],
    "PS17": [('    if raw[:2] in (b"\\xff\\xfe", b"\\xfe\\xff"):', '    if False:')],
    # after the review of the finished change
    "OF15": [(' and \\\n                            sha256(at) == files[k].get("sha256"):', ':')],
    "OF16": [('n.lower() == "stage1-brief.md" if a.dry_run', 'False if a.dry_run')],
    "OF17": [('lambda n: n.lower() == "stage1-brief.md" if a.dry_run\n                       else bool(D.OUTPUT_NAME.match(n))', 'lambda n: bool(D.OUTPUT_NAME.match(n))')],
    "DS15": [('    return used, [u for u in every if u not in used]', '    return every, []')],
    "DS16": [('        return get("profiles", chosen, key) if chosen and get("profiles", chosen, key)[0] else get(key)', '        return get(key)')],
    "DS17": [('[("the variable OPENCODE_CONFIG_CONTENT", inline or "")] + files', 'files')],
    "DS18": [('            not r.startswith(_UNKNOWN_COMMAND) for r in', '            True for r in')],
    "DS19": [('    except (ValueError, KeyError, TypeError, AttributeError):\n        return None', '    except (ValueError, KeyError, TypeError, AttributeError):\n        return [], every')],
    "DS20": [('            at = head.group(1).strip() + "."', '            at = ""')],
    "DS21": [('        chosen = m.group(1) if m else argv[i + 1] if x in ("--profile", "-p") and i + 1 < len(argv) else chosen', '        pass')],
    "NR10": [('len(echoed) == 1 and _OPTION.match(echoed[0]):', 'False:')],
    "NR11": [('#{1,6}\\s", raw) or _ALL_CLEAR.search(raw):', '#{1,6}\\s", raw):')],
    "NR12": [('or len(own) < 3', 'or True')],
    "NR13": [('or len(own) < 3', 'or False')],
    "PS18": [('files.total - files.read.get(path, 0) + size', 'files.total + size'), ('files.total += len(raw) - files.read.get(path, 0)', 'files.total += len(raw)')],
    "PS19": [('aside = why == _PACKED_WHY and files.resolve(place.strip()) is None', 'aside = False')],
    "PS20": [('aside = why == _PACKED_WHY and files.resolve(place.strip()) is None', 'aside = why == _PACKED_WHY')],
    "PS21": [('    if not rec["files"]:\n        skipped, packed = skipped + packed, []', '    if False:\n        skipped, packed = skipped + packed, []')],
    "PS22": [('                if x in _TOOL_DIRS:', '                if False:')],
    "PS23": [('        if got is None and self.repo and re.match(r"^/[^/]", rel):', '        if False:')],
    "PS24": [('            if why is None and not self._allowed(full):', '            if why is None and os.path.islink(full) and not real_inside(full, p):')],
    "PS25": [('    if res.get("compressed") and c[SEARCH_VERIFIED]:', '    if False:')],
    "NR14": [('_NARRATION.match(said) and not _RESULT.search(said))', 'False)')],
    "NR15": [('_NARRATION.match(said) and not _RESULT.search(said))', '_NARRATION.match(said))')],
    "NR16": [('len(echoed) == 1 and _OPTION.match(echoed[0]):', 'len(echoed) == 1:')],
    "PS26": [('        if path in self.skip_files: ', '        if False: ')],
    "PS27": [('[\\w.][\\w./\\\\-]*', '[A-Za-z0-9_.][A-Za-z0-9_./\\\\-]*')],
    "PS28": [('        if got is None and re.match(r"[^\\x00-\\x7f]", rel):', '        if False:')],
    "OF18": [('        for _d in [] if a.dry_run or', '        for _d in [] if True or')],
    "OF19": [('            if i == 24:\n                raise\n            threading.Event().wait(0.02 * (i + 1))\n    got', '            return None\n    got')],
    "DS22": [('    text = text.lstrip("\\ufeff")         # Windows', '    # Windows')],
    "DS23": [('(seat_model(seat) or data["model"])', 'str(seat_model(seat) or "")')],
    # RS25  one refused read counts as an empty or a changed file
    "RS25": [('if i + 1 == attempts or os.path.isdir(path):', 'if True:')],
    # RS26  a file that stays held is written over as if empty (health log, progress, consent)
    "RS26": [('        if update:\n            raise StateFileHeld', '        if False:\n            raise StateFileHeld')],
    # RS27  a digest is refused once and the file counts as changed
    "RS27": [('def sha256(path, attempts=20):', 'def sha256(path, attempts=1):')],
    # RS28  a held lock file is taken for another run's and left behind
    "RS28": [('return O.patient(lambda: O.read_bytes(self.path), self.path) == self.token',
              'return O.read_bytes(self.path) == self.token')],
    # RS29  a health entry that could not be written is dropped without a word
    "RS29": [('    if not _write_json(HEALTH_PATH, h):', '    if _write_json(HEALTH_PATH, h) is None:')],
    # RS30  the lock is not taken while the state folder does not exist yet
    "RS30": [('            os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)', '            pass')],
    # RS31  the files OpenCode 1 writes beside its own program count as project settings
    "RS31": [('_OPENCODE_OWN = {"bin", ', '_OPENCODE_OWN = {"bin"}; _ = {')],
    # RS32  the same files in a project's own folder no longer stop the send
    "RS32": [('_OPENCODE_OWN if os.path.normcase(d) == home else {"bin"}', '_OPENCODE_OWN')],
    "DS24": [('        if str(tok).startswith("--model="):', '        if False:')],
}


def _assert_no_duplicate_ids():
    """A duplicate key in MUTATIONS silently DELETES a mutation, and nothing complains.

    MEASURED 2026-08-25: two sessions added mutation groups to this file within minutes of
    each other and both chose the prefix `X`. Python keeps the last literal for a repeated
    dict key, so four mutations vanished at import -- no error, no warning, and `mutate.sh`
    went on printing a green line for the four ids that survived. A harness whose whole
    purpose is to prove guards are tested had quietly stopped testing four of them.

    This reads the SOURCE rather than the dict, because by the time the dict exists the
    evidence is gone -- that is the entire failure mode.
    """
    import collections
    import re as _re
    src = io.open(os.path.abspath(__file__), encoding="utf-8").read()
    ids = _re.findall(r'^    "([A-Z]+[0-9]+)":', src, _re.M)
    dupes = sorted(k for k, n in collections.Counter(ids).items() if n > 1)
    if dupes:
        sys.exit("DUPLICATE MUTATION ID(S) %s -- each one SILENTLY DELETED a mutation at "
                 "import. Rename one group to an unused prefix; do not merge them, or a "
                 "guard loses its only test." % ", ".join(dupes))
    return len(ids)


def main():
    _assert_no_duplicate_ids()
    if len(sys.argv) != 3:
        sys.exit("usage: _mutate_apply.py <MUTATION> <target.py>")
    name, target = sys.argv[1], sys.argv[2]
    if name not in MUTATIONS:
        sys.exit("unknown mutation %s" % name)
    s = io.open(target, encoding="utf-8").read()
    for old, new in MUTATIONS[name]:
        if old not in s:
            sys.exit("MUTATION %s DID NOT APPLY: anchor moved in %s\n  %r"
                     % (name, target, old[:90]))
        s = s.replace(old, new, 1)
    io.open(target, "w", encoding="utf-8", newline="").write(s)
    return 0


if __name__ == "__main__":
    sys.exit(main())
