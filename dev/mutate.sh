#!/usr/bin/env bash
# mutate.sh -- break the guards on purpose and prove the tests notice.
#
# A regression test that has never failed against the real defect is decoration. This script
# applies each documented mutation to a COPY of the module, runs the suite against the copy,
# and prints the failure count. Nothing in the repository is modified.
#
# Expected (measured 2026-08-22):
#   gate    M1 -> 16   M2 -> 9   M3 -> 1   M4 -> 1   M5 -> 1   M6 -> 2
#   engine  E1 -> 5    E2 -> 1   E3 -> 2   E4 -> 3   E5 -> 1
#   round   R1 -> 2    R2 -> 2   R3 -> 1   R4 -> 1   R5 -> 1   R6 -> 2
#           (R* are the 2026-08-22 consult-round findings; see test_round_20260822.py)
# A mutation that yields 0 failures means the guard it breaks is UNTESTED -- fix the suite,
# not the number.
#
# Usage:
#   bash mutate.sh                 # the false-green gate (M1..M6)
#   bash mutate.sh --engine        # the dispatch engine (E1..E5)
#   bash mutate.sh --narration     # narration wearing a review's clothes (W1..W6)
#   bash mutate.sh --usagescan     # brief checklist, archiver, probe retry (Z1..Z6)
#   bash mutate.sh --planfile      # plan-file recovery x the challenge (X1..X4)
#   bash mutate.sh --manifest      # ROUND.json vs the files it names (N1..N4)
#   bash mutate.sh --auth          # the Claude seat's auth-status probe (A1..A5)
#   bash mutate.sh --coverage      # a seat that SAYS it did not review (D1..D8)
#   bash mutate.sh --resume        # --resume merges, never drops an answer (K1..K5)
#   bash mutate.sh --free          # the free seat's PWD, opencode config, stream parsing (F1..F6)
#   bash mutate.sh --hardening     # the second release review's fixes (H1..H15)
#   bash mutate.sh --hardening3    # the third release review's fixes (J1..J19)
#   bash mutate.sh --hardening4    # the fourth release review's fixes (P1..P16)
#   bash mutate.sh --hardening5    # the fifth release review's fixes (Q1..Q20)
#   bash mutate.sh --hardening6    # the sixth release review's fixes (G1..G15)
#   bash mutate.sh --hardening8    # the eighth release review's fixes (B1..B5)
#   bash mutate.sh --hardening9    # the ninth release review's fixes (Y1..Y7)
#   bash mutate.sh --debate        # v1.1 debate mode: evidence check, routing, guard, evidence-not-opinion (L1..L40)
#   bash mutate.sh --findings      # per-finding evidence labels in a round (C1..C29, EV1..EV13)
#   bash mutate.sh --jobkill       # v1.1 Windows job-object tree kill (O1..O2)
#   bash mutate.sh --echo          # v1.1 brief echoed to stderr is not a refusal (I1..I2)
#   bash mutate.sh --challenge     # 1.2 challenge and answer-validation engine (CB1..CB30)
#   bash mutate.sh --installers    # 1.2 installer rollback, no-merge move, agreement (IA1..IA16)
#   bash mutate.sh --launchers     # 1.2 one launcher, drift consent, kept output, confirmed kill (LA1..LA9)
#   bash mutate.sh --roundstate    # 1.2 consent, resume, round state, settings guard (RS1..RS32)
#   bash mutate.sh --v121          # 1.2.1 student conditions, finding layouts, small debts, reviews (SC, FL, SD, RW, RX, RY, RZ, RU, RT, BS)
#   bash mutate.sh --v122          # 1.2.2 own files, consent text, no review, paths and searches (OF, DS, NR, PS)
#   bash mutate.sh --owner         # 1.2 owner decisions and explicit effort (OD1..OD11)
#   bash mutate.sh --all
#   bash mutate.sh M3 E1
set -uo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$HERE/.." && pwd)"
if command -v python3 >/dev/null 2>&1; then PY=python3; else PY=python; fi

MUTANTS=()
case "${1:-}" in
  --engine) MUTANTS=(E1 E2 E3 E4 E5) ;;
  --round)  MUTANTS=(R1 R2 R3 R4 R5 R6 S1 S2 S3 S4 T1 T2 T3 T4) ;;
  --resilience) MUTANTS=(U1 U2 U3 U4 U5 U6 U7 U8 V1 V2 V3 V4) ;;
  --narration)  MUTANTS=(W1 W2 W3 W4 W5 W6) ;;
  --planfile)   MUTANTS=(X1 X2 X3 X4) ;;
  --usagescan)  MUTANTS=(Z1 Z2 Z3 Z4 Z5 Z6 Z7) ;;
  --manifest)   MUTANTS=(N1 N2 N3 N4) ;;
  --auth)       MUTANTS=(A1 A2 A3 A4 A5) ;;
  --coverage)   MUTANTS=(D1 D2 D3 D4 D5 D6 D7 D8) ;;
  --resume)     MUTANTS=(K1 K2 K3 K4 K5) ;;
  --free)       MUTANTS=(F1 F2 F3 F4 F5 F6) ;;
  --hardening) MUTANTS=(H1 H2 H3 H4 H5 H6 H7 H8 H9 H10 H11 H12 H13 H14 H15) ;;
  --hardening3) MUTANTS=(J1 J2 J3 J4 J5 J6 J7 J8 J9 J10 J11 J12 J13 J14 J15 J16 J17 J18 J19) ;;
  --hardening4) MUTANTS=(P1 P2 P3 P4 P5 P6 P7 P8 P9 P10 P11 P12 P13 P14 P15 P16) ;;
  --hardening5) MUTANTS=(Q1 Q2 Q3 Q4 Q5 Q6 Q7 Q8 Q9 Q10 Q11 Q12 Q13 Q14 Q15 Q16 Q17 Q18 Q19 Q20) ;;
  --hardening6) MUTANTS=(G1 G2 G3 G4 G5 G6 G7 G8 G9 G10 G11 G12 G13 G14 G15) ;;
  --hardening8) MUTANTS=(B1 B2 B3 B4 B5) ;;
  --hardening9) MUTANTS=(Y1 Y2 Y3 Y4 Y5 Y6 Y7) ;;
  --debate)     MUTANTS=(L1 L2 L3 L4 L5 L6 L7 L8 L9 L10 L11 L12 L13 L14 L15 L16 L17 L18 L19 L20 L21 L22 L23 L24 L25 L26 L27 L28 L29 L30 L31 L32 L33 L34 L35 L36 L37 L38 L39 L40 DV1 DV2 DV3 DV4 DV5 DV6 DV7 DV8) ;;
  --findings)   MUTANTS=(C1 C2 C3 C4 C5 C6 C7 C8 C9 C10 C11 C12 C13 C14 C15 C16 C17 C18 C19 C20 C21 C22 C23 C24 C25 C26 C27 C28 C29 EV1 EV2 EV3 EV4 EV5 EV6 EV7 EV8 EV9 EV10 EV11 EV12 EV13) ;;
  --jobkill)    MUTANTS=(O1 O2) ;;
  --echo)       MUTANTS=(I1 I2) ;;
  --challenge)  MUTANTS=(CB1 CB2 CB3 CB4 CB5 CB6 CB7 CB8 CB9 CB10 CB11 CB12 CB13 CB14 CB15 CB16 CB17 CB18 CB19 CB20 CB21 CB22 CB23 CB24 CB25 CB26 CB27 CB28 CB29 CB30) ;;
  --installers) MUTANTS=(IA1 IA2 IA3 IA4 IA5 IA6 IA7 IA8 IA9 IA10 IA11 IA12 IA13 IA14 IA15 IA16) ;;
  --launchers)  MUTANTS=(LA1 LA2 LA3 LA4 LA5 LA6 LA7 LA8 LA9) ;;
  --roundstate) MUTANTS=(RS1 RS2 RS3 RS4 RS5 RS6 RS7 RS8 RS9 RS10 RS11 RS12 RS13 RS14 RS15 RS16 RS17 RS18 RS19 RS20 RS21 RS22 RS23 RS24 RS25 RS26 RS27 RS28 RS29 RS30 RS31 RS32) ;;
  --owner)      MUTANTS=(OD1 OD2 OD3 OD4 OD5 OD6 OD7 OD8 OD9 OD10 OD11) ;;
  --v121)       MUTANTS=(SC1 SC2 SC3 SC4 SC5 FL1 FL2 FL3 SD1 SD2 SD3 SD4 SD5 SD6 SD7 SD8 RW1 RW2 RW3 RW4 RW5 RW6 RW7 RW8 RW9 RW10 RW11 RW12 RW13 RW14 RW15 RW16 RX1 RX2 RX3 RX4 RX5 RX6 RX7 RX8 RX9 RX10 RX11 RX12 RX13 RX14 RX15 RX16 RX17 RX18 RX19 RX20 RX21 RX22 RX23 RX24 RX25 RX26 RX27 RX28 RX29 RX30 RX31 RX32 RX33 RX34 RY1 RY2 RY3 RY4 RY5 RY6 RY7 RY8 RY9 RY10 RY11 RY12 RY13 RY14 RY15 RZ1 RZ2 RZ3 RZ4 RZ5 RZ6 RZ7 RZ8 RZ9 RZ10 RZ11 RZ12 RU1 RU2 RU3 RU4 RU5 RU6 RU7 RU8 RU9 RU10 RU11 RU12 RU13 RU14 RU15 RU16 RT1 RT2 RT3 RT4 RT5 RT6 RT7 RT8 RT9 BS1 BS2 BS3 BS4 BS5 BS6 BS7 BS8 BS9 BS10 BS11 BS12 BS13 BS14 BS15 BS16 BS17 BS18 BS19 BS20 BS21 BS22 BS23 BS24 BS25 BS26 BS27 BS28 BS29 BS30 BS31 BS32 BS33 BS34 BS35 BS36 BS37) ;;
  --v122)       MUTANTS=(OF1 OF2 OF3 OF4 OF5 OF6 OF7 OF8 OF9 OF10 OF11 OF12 OF13 OF14 DS1 DS2 DS3 DS4 DS5 DS6 DS7 DS8 DS9 DS10 DS11 DS12 DS13 DS14 NR1 NR2 NR3 NR4 NR5 NR6 NR7 NR8 NR9 PS1 PS2 PS3 PS4 PS5 PS6 PS7 PS8 PS9 PS10 PS11 PS12 PS13 PS14 PS15 PS16 PS17 OF15 OF16 OF17 DS15 DS16 DS17 DS18 DS19 DS20 DS21 NR10 NR11 NR12 NR13 PS18 PS19 PS20 PS21 PS22 PS23 PS24 PS25 NR14 NR15 NR16 PS26 PS27 PS28 OF18 OF19 DS22 DS23 DS24) ;;
  --all)    MUTANTS=(M1 M2 M3 M4 M5 M6 E1 E2 E3 E4 E5 R1 R2 R3 R4 R5 R6 S1 S2 S3 S4 T1 T2 T3 T4 U1 U2 U3 U4 U5 U6 U7 U8 V1 V2 V3 V4 W1 W2 W3 W4 W5 W6 X1 X2 X3 X4 Z1 Z2 Z3 Z4 Z5 Z6 Z7 N1 N2 N3 N4 A1 A2 A3 A4 A5 D1 D2 D3 D4 D5 D6 D7 D8 K1 K2 K3 K4 K5 F1 F2 F3 F4 F5 F6 H1 H2 H3 H4 H5 H6 H7 H8 H9 H10 H11 H12 H13 H14 H15 J1 J2 J3 J4 J5 J6 J7 J8 J9 J10 J11 J12 J13 J14 J15 J16 J17 J18 J19 P1 P2 P3 P4 P5 P6 P7 P8 P9 P10 P11 P12 P13 P14 P15 P16 Q1 Q2 Q3 Q4 Q5 Q6 Q7 Q8 Q9 Q10 Q11 Q12 Q13 Q14 Q15 Q16 Q17 Q18 Q19 Q20 G1 G2 G3 G4 G5 G6 G7 G8 G9 G10 G11 G12 G13 G14 G15 B1 B2 B3 B4 B5 Y1 Y2 Y3 Y4 Y5 Y6 Y7 L1 L2 L3 L4 L5 L6 L7 L8 L9 L10 L11 L12 L13 L14 L15 L16 L17 L18 L19 L20 L21 L22 L23 L24 L25 L26 L27 L28 L29 L30 L31 L32 L33 L34 L35 L36 L37 L38 L39 L40 C1 C2 C3 C4 C5 C6 C7 C8 C9 C10 C11 C12 C13 C14 C15 C16 C17 C18 C19 C20 C21 C22 C23 C24 C25 C26 C27 C28 C29 EV1 EV2 EV3 EV4 EV5 EV6 EV7 EV8 EV9 EV10 EV11 EV12 EV13 DV1 DV2 DV3 DV4 DV5 DV6 DV7 DV8 O1 O2 I1 I2 CB1 CB2 CB3 CB4 CB5 CB6 CB7 CB8 CB9 CB10 CB11 CB12 CB13 CB14 CB15 CB16 CB17 CB18 CB19 CB20 CB21 CB22 CB23 CB24 CB25 CB26 CB27 CB28 CB29 CB30 MS1 MS2 MS3 QC1 QC2 IA1 IA2 IA3 IA4 IA5 IA6 IA7 IA8 IA9 IA10 IA11 IA12 IA13 IA14 IA15 IA16 LA1 LA2 LA3 LA4 LA5 LA6 LA7 LA8 LA9 SA1 SA2 SA3 SA4 DF1 RS1 RS2 RS3 RS4 RS5 RS6 RS7 RS8 RS9 RS10 RS11 RS12 RS13 RS14 RS15 RS16 RS17 RS18 RS19 RS20 RS21 RS22 RS23 RS24 RS25 RS26 RS27 RS28 RS29 RS30 RS31 RS32 OD1 OD2 OD3 OD4 OD5 OD6 OD7 OD8 OD9 OD10 OD11 RV1 RV2 RV3 RV4 RV5 RV6 RV7 RV8 RV9 RV10 SC1 SC2 SC3 SC4 SC5 FL1 FL2 FL3 SD1 SD2 SD3 SD4 SD5 SD6 SD7 SD8 RW1 RW2 RW3 RW4 RW5 RW6 RW7 RW8 RW9 RW10 RW11 RW12 RW13 RW14 RW15 RW16 RX1 RX2 RX3 RX4 RX5 RX6 RX7 RX8 RX9 RX10 RX11 RX12 RX13 RX14 RX15 RX16 RX17 RX18 RX19 RX20 RX21 RX22 RX23 RX24 RX25 RX26 RX27 RX28 RX29 RX30 RX31 RX32 RX33 RX34 RY1 RY2 RY3 RY4 RY5 RY6 RY7 RY8 RY9 RY10 RY11 RY12 RY13 RY14 RY15 RZ1 RZ2 RZ3 RZ4 RZ5 RZ6 RZ7 RZ8 RZ9 RZ10 RZ11 RZ12 RU1 RU2 RU3 RU4 RU5 RU6 RU7 RU8 RU9 RU10 RU11 RU12 RU13 RU14 RU15 RU16 RT1 RT2 RT3 RT4 RT5 RT6 RT7 RT8 RT9 BS1 BS2 BS3 BS4 BS5 BS6 BS7 BS8 BS9 BS10 BS11 BS12 BS13 BS14 BS15 BS16 BS17 BS18 BS19 BS20 BS21 BS22 BS23 BS24 BS25 BS26 BS27 BS28 BS29 BS30 BS31 BS32 BS33 BS34 BS35 BS36 BS37 OF1 OF2 OF3 OF4 OF5 OF6 OF7 OF8 OF9 OF10 OF11 OF12 OF13 OF14 DS1 DS2 DS3 DS4 DS5 DS6 DS7 DS8 DS9 DS10 DS11 DS12 DS13 DS14 NR1 NR2 NR3 NR4 NR5 NR6 NR7 NR8 NR9 PS1 PS2 PS3 PS4 PS5 PS6 PS7 PS8 PS9 PS10 PS11 PS12 PS13 PS14 PS15 PS16 PS17 OF15 OF16 OF17 DS15 DS16 DS17 DS18 DS19 DS20 DS21 NR10 NR11 NR12 NR13 PS18 PS19 PS20 PS21 PS22 PS23 PS24 PS25 NR14 NR15 NR16 PS26 PS27 PS28 OF18 OF19 DS22 DS23 DS24) ;;
  "")       MUTANTS=(M1 M2 M3 M4 M5 M6) ;;
  *)        MUTANTS=("$@") ;;
esac

# NO DUPLICATE `case` LABELS. A shell `case` takes the FIRST matching branch and says
# nothing about the rest, so a second `--planfile)` or `X*)` added later is DEAD -- and its
# mutations silently run under whatever the earlier label chose.
#
# Measured 2026-08-25, and it is why this check exists rather than a note: two sessions
# hardened the same module within one hour and both added selectors. `--planfile` resolved
# to the OTHER family's ids, every one of them reported "MUTATION FAILED TO APPLY", and the
# `X*)` route silently disabled `--usagescan`'s routing to its own suite. `_mutate_apply.py`
# already refuses duplicate ids on the Python side; this is the same failure one file over.
# `tr -d '[:space:]'` IS THE WRONG TOOL HERE and the first version used it: GNU tr honours
# the class, newlines included, so every label collapsed onto ONE line and `uniq -d` saw a
# single record. The guard reported clean against a file with a real duplicate in it -- a
# decoration inside the check that exists to stop decorations. `sed` trims the indent and
# leaves the line structure alone. Caught only by running the two-sided control.
# SCOPED PER `case` BLOCK. The second version keyed on the label alone and reported the
# CLEAN file dirty: `*)` is the default arm of BOTH case statements here, which is correct
# shell and not a duplicate at all. A gate that cries wolf on a healthy tree gets disabled,
# so the key is (block number, label) -- a repeat only counts inside one case.
dupe_labels="$(awk '
  /^[[:space:]]*case[[:space:]]/ { blk++; next }
  blk && match($0, /^[[:space:]]+[^ )]+\)/) {
      lbl = substr($0, RSTART, RLENGTH); sub(/^[[:space:]]+/, "", lbl);
      print blk "\t" lbl }
' "$0" | sort | uniq -d | cut -f2 | tr '\n' ' ')"
if [ -n "${dupe_labels// /}" ]; then
  echo "!! DUPLICATE case LABEL(S) in $(basename "$0"): $dupe_labels"
  echo "   A shell case takes the FIRST match, so the later branch never runs and the"
  echo "   mutations it names are tested by the wrong suite -- or not at all."
  exit 1
fi

# COMPILE-CHECK EVERY SOURCE FIRST.
#
# Six times in three days, content containing backslash escapes was written through a Bash
# heredoc and came back with the escapes eaten -- a literal newline inside a string literal,
# producing a file that will not parse. The lesson was written down after the first one and
# did not stop the next five, so it is a check now rather than a note. A mangled source
# otherwise surfaces as "MUTATION FAILED TO APPLY (anchor moved)" for every mutation at once,
# which points at the wrong thing entirely.
for f in "$HERE"/*.py "$ROOT"/scripts/*.py "$ROOT"/tests/*.py; do
  if ! "$PY" -m py_compile "$f" 2>/dev/null; then
    echo "!! $(basename "$f") DOES NOT PARSE."
    "$PY" -m py_compile "$f" 2>&1 | tail -3
    echo "   If this is an unterminated string literal, suspect a heredoc that ate a \\n."
    echo "   Rewrite that file with the Write/Edit tool, never a heredoc."
    exit 1
  fi
done

# EVERY ANCHOR UNIQUE. A mutation replaces the first match of its anchor; an anchor that
# occurs twice mutates whichever comes first, which a later edit can silently change (a merge on
# 2026-12-19 put new code above four anchors). check_anchors.py finds it in a second.
"$PY" "$HERE/check_anchors.py" > /dev/null || { "$PY" "$HERE/check_anchors.py"; exit 1; }

rc_total=0
controlled=""
# Seconds one suite may take. Without `timeout` (some Macs) a frozen suite has to be stopped by hand.
LIMIT="${CONSULT_MUTATE_LIMIT:-600}"
limited() { local t="$1"; shift; if command -v timeout >/dev/null; then timeout -k 10 "$t" "$@"; else "$@"; fi; }
for m in "${MUTANTS[@]}"; do
  d="$(mktemp -d)"
  # Mirror the repo layout in the copy: scripts/, tests/ (with conftest.py), seats.json.
  mkdir -p "$d/scripts" "$d/tests" || { echo "$m -> cannot create scratch"; rc_total=1; continue; }
  cp "$ROOT/seats.json" "$d/seats.json" && cp "$ROOT"/scripts/*.py "$d/scripts/"      && cp "$ROOT"/tests/*.py "$d/tests/"      || { echo "$m -> copy into scratch failed"; rc_total=1; rm -rf "$d"; continue; }
  # The whole shipped tree, not only for the installer suites: a suite that reads SKILL.md or runs
  # an installer fails in a copy without it, and that failure looked like a caught mutation.
  cp "$ROOT"/install.sh "$ROOT"/install.ps1 "$ROOT"/SKILL.md "$ROOT"/README.md "$ROOT"/LICENSE "$ROOT"/CHANGELOG.md "$d/" &&
      cp -R "$ROOT"/references "$ROOT"/examples "$d/" &&
      mkdir -p "$d/dev" && cp "$ROOT"/dev/mutate.sh "$ROOT"/dev/_mutate_apply.py "$d/dev/" ||
      { echo "$m -> copy of the installers into scratch failed"; rc_total=1; rm -rf "$d"; continue; }
  # THE UNMUTATED COPY MUST IMPORT. A module missing from the copy makes every suite die on
  # ImportError, which would report every mutant "caught" while nothing was tested.
  if ! (cd "$d/scripts" && "$PY" -c "import consult, validate_output" >/dev/null 2>&1); then
    echo "!! $m -> the scratch copy does not import:"
    (cd "$d/scripts" && "$PY" -c "import consult, validate_output" 2>&1 | tail -2)
    rm -rf "$d"; exit 1
  fi
  case "$m" in
    SA*)       suite="test_shim_args_stdin_20261219.py"; target="scripts/consult.py" ;;
    OF3|OF4|OF5|OF6|OF7|OF8|OF9|OF15|OF19) suite="test_only_own_files_20261223.py"; target="scripts/outfiles.py" ;;
    OF12)      suite="test_only_own_files_20261223.py"; target="scripts/debate.py" ;;
    OF*)       suite="test_only_own_files_20261223.py"; target="scripts/consult.py" ;;
    DS*)       suite="test_disclosure_20261223.py"; target="scripts/consult.py" ;;
    NR*)       suite="test_no_review_20261223.py"; target="scripts/validate_output.py" ;;
    PS14|PS15) suite="test_paths_and_searches_20261223.py"; target="scripts/consult.py" ;;
    PS*)       suite="test_paths_and_searches_20261223.py"; target="scripts/findings.py" ;;
    DF1)       suite="test_drift_forbidden_20261219.py"; target="scripts/model_drift.py" ;;
    # IA*/LA* come first: a shell case takes the first match, and I*) / L*) below would take them.
    IA9|IA10|IA11|IA12|IA13|IA14|IA15) suite="test_install_hardening_20261219.py"; target="install.ps1" ;;
    IA*)       suite="test_install_hardening_20261219.py"; target="install.sh" ;;
    LA7|LA8|LA9) suite="test_launch_kill_20261219.py"; target="scripts/model_drift.py" ;;
    LA*)       suite="test_launch_kill_20261219.py"; target="scripts/consult.py" ;;
    MS*)       suite="test_model_drift_skip_20261219.py"; target="scripts/model_drift.py" ;;
    QC1)       suite="test_quote_code_span_20261219.py"; target="scripts/findings.py" ;;
    QC2)       suite="test_quote_code_span_20261219.py"; target="scripts/debate.py" ;;
    EV2)       suite="test_paths_and_searches_20261223.py"; target="scripts/findings.py" ;;
    EV6|EV8|EV9) suite="test_evidence_rule_v2_20261219.py"; target="scripts/consult.py" ;;
    EV7)       suite="test_evidence_rule_v2_20261219.py"; target="scripts/consult_config.py" ;;
    EV10)      suite="test_findings_evidence_20261218.py"; target="scripts/consult.py" ;;
    EV*)       suite="test_evidence_rule_v2_20261219.py"; target="scripts/findings.py" ;;
    E*)        suite="test_consult.py";         target="scripts/consult.py" ;;
    L*)        suite="test_debate_20261218.py"; target="scripts/debate.py" ;;
    CB1|CB2|CB3|CB4|CB5|CB6|CB7|CB8|CB9|CB10|CB11) suite="test_challenge_engine_20261219.py"; target="scripts/validate_output.py" ;;
    CB12)      suite="test_challenge_engine_20261219.py"; target="scripts/challenge_analysis.py" ;;
    CB*)       suite="test_challenge_engine_20261219.py"; target="scripts/consult.py" ;;
    SC*)       suite="test_student_conditions_20261222.py"; target="scripts/consult.py" ;;
    C9|C10|C27|C29) suite="test_findings_evidence_20261218.py"; target="scripts/consult.py" ;;
    C*)        suite="test_findings_evidence_20261218.py"; target="scripts/findings.py" ;;
    FL*)       suite="test_findings_layouts_20261222.py"; target="scripts/findings.py" ;;
    SD8)       suite="test_small_debts_20261222.py"; target="install.ps1" ;;
    SD*)       suite="test_small_debts_20261222.py"; target="scripts/consult.py" ;;
    OD1|OD2)   suite="test_owner_decisions_20261219.py"; target="scripts/validate_output.py" ;;
    RW11|RW12) suite="test_guards_20261222.py"; target="scripts/consult.py" ;;
    RU13|RX1|RX2|RX3|RX12|RX16|RX18|RX19|RY2|RZ4|RZ5|RZ6|RZ8) suite="test_guards_20261222.py"; target="scripts/findings.py" ;;
    RW1|RW2|RW3|RW4|RW5) suite="test_review_r1_20261222.py"; target="scripts/findings.py" ;;
    RW*)       suite="test_review_r1_20261222.py"; target="scripts/consult.py" ;;
    BS5|BS19)  suite="test_unplaced_20261222.py"; target="scripts/consult.py" ;;
    BS*)       suite="test_unplaced_20261222.py"; target="scripts/findings.py" ;;
    RT7)       suite="test_review_r6_20261222.py"; target="scripts/consult.py" ;;
    RT*|RX5|RY5|RZ2|RZ3|RU2|RU4|RU8) suite="test_review_r6_20261222.py"; target="scripts/findings.py" ;;
    RU10|RU11|RU12) suite="test_review_r5_20261222.py"; target="scripts/consult.py" ;;
    RU*)       suite="test_review_r5_20261222.py"; target="scripts/findings.py" ;;
    RX22|RX23) suite="test_review_r5_20261222.py"; target="scripts/consult.py" ;;
    RX34)      suite="test_review_r2_20261222.py"; target="install.ps1" ;;
    RX6|RX16|RX17|RX19) suite="test_review_r3_20261222.py"; target="scripts/findings.py" ;;
    RX30|RX32|RY11|RY13) suite="test_review_r3_20261222.py"; target="scripts/consult.py" ;;
    RX3|RY3) suite="test_review_r4_20261222.py"; target="scripts/findings.py" ;;
    RY12|RY14|RZ12) suite="test_review_r4_20261222.py"; target="scripts/consult.py" ;;
    RZ*)       suite="test_review_r4_20261222.py"; target="scripts/findings.py" ;;
    RY*)       suite="test_review_r3_20261222.py"; target="scripts/findings.py" ;;
    RX1|RX2|RX4|RX7|RX8|RX9|RX10|RX11|RX12|RX13|RX14|RX15|RX18) suite="test_review_r2_20261222.py"; target="scripts/findings.py" ;;
    RX*)       suite="test_review_r2_20261222.py"; target="scripts/consult.py" ;;
    RV*)       suite="test_review_r1_20261220.py"; target="scripts/consult.py" ;;
    OD*)       suite="test_owner_decisions_20261219.py"; target="scripts/consult.py" ;;
    O*)        suite="test_job_kill_20261218.py"; target="scripts/consult.py" ;;
    I*)        suite="test_brief_echo_20261218.py"; target="scripts/validate_output.py" ;;
    RS25|RS27) suite="test_round_state_20261219.py"; target="scripts/outfiles.py" ;;
    RS*)       suite="test_round_state_20261219.py"; target="scripts/consult.py" ;;
    R2|R3)     suite="test_round_20260822.py";  target="scripts/consult.py" ;;
    R*)        suite="test_round_20260822.py";  target="scripts/validate_output.py" ;;
    S*)        suite="test_round2_20260822.py"; target="scripts/validate_output.py" ;;
    T*)        suite="test_round3_20260822.py"; target="scripts/validate_output.py" ;;
    U5)        suite="test_resilience.py";       target="scripts/validate_output.py" ;;
    U*)        suite="test_resilience.py";       target="scripts/consult.py" ;;
    V*)        suite="test_launch_20260825.py";  target="scripts/validate_output.py" ;;
    W*)        suite="test_narration_20260825.py"; target="scripts/validate_output.py" ;;
    X*)        suite="test_planfile_challenge_20260825.py"; target="scripts/validate_output.py" ;;
    Z6)        suite="test_usagescan_20260825.py"; target="scripts/validate_output.py" ;;
    Z*)        suite="test_usagescan_20260825.py"; target="scripts/consult.py" ;;
    N*)        suite="test_manifest_20260825.py"; target="scripts/consult.py" ;;
    A*)        suite="test_auth_probe_20260925.py"; target="scripts/consult.py" ;;
    DV*)       suite="test_debate_evidence_v2_20261219.py"; target="scripts/debate.py" ;;
    D*)        suite="test_declared_coverage_20261001.py"; target="scripts/validate_output.py" ;;
    K*)        suite="test_resume_merge_20260928.py"; target="scripts/consult.py" ;;
    F5|F6)     suite="test_free_seat_20261006.py"; target="scripts/validate_output.py" ;;
    H1|H2|H3|H4) suite="test_release_hardening_20261210.py"; target="scripts/validate_output.py" ;;
    H14)       suite="test_release_hardening_20261210.py"; target="scripts/model_drift.py" ;;
    H*)        suite="test_release_hardening_20261210.py"; target="scripts/consult.py" ;;
    J19)       suite="test_declared_coverage_20261001.py"; target="scripts/validate_output.py" ;;
    J3|J4|J5|J6|J7|J8|J9) suite="test_release_hardening_r3_20261210.py"; target="scripts/validate_output.py" ;;
    J17|J18)   suite="test_release_hardening_r3_20261210.py"; target="scripts/model_drift.py" ;;
    J*)        suite="test_release_hardening_r3_20261210.py"; target="scripts/consult.py" ;;
    Y*)        suite="test_release_hardening_r9_20261211.py"; target="scripts/consult.py" ;;
    B3)        suite="test_release_hardening_r8_20261210.py"; target="scripts/validate_output.py" ;;
    B*)        suite="test_release_hardening_r8_20261210.py"; target="scripts/consult.py" ;;
    G5|G14)    suite="test_release_hardening_r6_20261210.py"; target="scripts/validate_output.py" ;;
    G*)        suite="test_release_hardening_r6_20261210.py"; target="scripts/consult.py" ;;
    Q10|Q17|Q18) suite="test_release_hardening_r5_20261210.py"; target="scripts/validate_output.py" ;;
    Q*)        suite="test_release_hardening_r5_20261210.py"; target="scripts/consult.py" ;;
    P13|P15)   suite="test_release_hardening_r4_20261210.py"; target="scripts/validate_output.py" ;;
    P*)        suite="test_release_hardening_r4_20261210.py"; target="scripts/consult.py" ;;
    F*)        suite="test_free_seat_20261006.py"; target="scripts/consult.py" ;;
    *)         suite="test_validate_output.py"; target="scripts/validate_output.py" ;;
  esac
  # CONTROL: the suite must pass in the copy BEFORE the mutation, once per suite; otherwise its
  # failures say nothing about the guard (2026-12-22: three always failed there).
  case " $controlled " in *" $suite "*) ;; *)
    if ! ( cd "$d" && limited $((LIMIT / 2)) "$PY" -m pytest -q -p no:cacheprovider "tests/$suite" > control.log 2>&1 ); then
      echo "!! $m -> CONTROL FAILED: tests/$suite fails, or takes over $((LIMIT / 2)) s, without any mutation"
      grep -E "^(FAILED|ERROR)" "$d/control.log" | head -5
      rc_total=1; rm -rf "$d"; continue
    fi
    controlled="$controlled $suite" ;;
  esac
  ( cd "$d" && "$PY" "$HERE/_mutate_apply.py" "$m" "$target" ) || {
      echo "$m -> MUTATION FAILED TO APPLY (anchor moved)"; rc_total=1; rm -rf "$d"; continue; }
  # pytest, not the file's own __main__ runner: the suites rely on conftest.py fixtures.
  # A guard against a freeze is broken by a freeze: past the limit (the suite passed in half of it
  # above) that is its own result, never a pass.
  ( cd "$d" && limited "$LIMIT" "$PY" -m pytest -q -p no:cacheprovider "tests/$suite" > run.log 2>&1 )
  ran=$?
  # The summary line, wherever it is: a warning printed at exit can come after it.
  last="$(grep -E "^=* ?[0-9]+ (failed|passed|error|skipped)" "$d/run.log" | tail -1)"
  [ -n "$last" ] || last="$(tail -1 "$d/run.log")"
  [ "$ran" = 124 ] || [ "$ran" = 137 ] && last="caught by time limit ($LIMIT s)"
  case "$last" in
    "caught by time limit"*) n="$last" ;;
    *" failed"*) n="$(echo "$last" | grep -oE '[0-9]+ failed' | grep -oE '[0-9]+') failure(s)" ;;
    *" passed"*) n="0 failure(s)" ;;
    *) n="$last" ;;
  esac
  echo "$m -> $n"
  # Anything that is not "<N> failure(s)" with N>0 means the mutation proved nothing:
  # either the guard is untested, or the suite could not even run.
  case "$n" in
    "0 failure(s)") echo "   !! $m broke a guard nothing tests"; rc_total=1 ;;
    *" failure(s)"|"caught by time limit"*) : ;;
    *) echo "   !! $m did not produce a test result -- the suite failed to run"; rc_total=1 ;;
  esac
  rm -rf "$d"
done
exit $rc_total
