"""Extract Paragraph: Extract Method for COBOL, a span PERFORMed from a new paragraph."""

from __future__ import annotations

from dataclasses import dataclass

import pytest

from repowise.core.analysis.health.refactoring import extract_paragraph as xp
from repowise.core.analysis.health.refactoring.extract_method import ExtractMethodDetector
from repowise.core.analysis.health.refactoring.models import RefactoringContext

pytestmark = pytest.mark.usefixtures("cobol_grammar")


@dataclass
class _Finding:
    biomarker_type: str
    function_name: str
    line_start: int
    health_impact: float


def _program(*procedure: str) -> bytes:
    lines = [
        "       IDENTIFICATION DIVISION.",
        "       PROGRAM-ID. DEMO.",
        "       DATA DIVISION.",
        "       WORKING-STORAGE SECTION.",
        "       01 WS-A PIC 9.",
        "       PROCEDURE DIVISION.",
        *procedure,
    ]
    return ("\n".join(lines) + "\n").encode()


#: MAIN-PARA ends in GOBACK, so nothing falls into what follows it.
_MAIN = (
    "       MAIN-PARA.",
    "           PERFORM WORK-PARA THRU WORK-PARA-EXIT",
    "           PERFORM SET-ATTRS THRU SET-ATTRS-EXIT",
    "           GOBACK.",
)

def _dispatch(subject: str, total: str) -> tuple[str, ...]:
    """One EVALUATE with a decision in two of its arms: CCN 5, ten lines."""
    return (
        f"           EVALUATE {subject}",
        "              WHEN 1",
        "                  IF WS-B = 1",
        f"                      ADD 1 TO {total}",
        "                  END-IF",
        "              WHEN 2",
        "                  IF WS-B = 3",
        f"                      SUBTRACT 1 FROM {total}",
        "                  END-IF",
        "              WHEN OTHER",
        f"                  MOVE 0 TO {total}",
        "           END-EVALUATE",
    )


_WORK = (
    "       WORK-PARA.",
    *_dispatch("WS-C", "WS-D"),
    "",
    *_dispatch("WS-F", "WS-G"),
    "",
    "           IF WS-D > 9",
    "               GO TO WORK-PARA-EXIT",
    "           END-IF",
    "           IF WS-E = 1",
    "               DISPLAY 'ONE'",
    "           END-IF",
    "           IF WS-E = 2",
    "               DISPLAY 'TWO'",
    "           END-IF",
    "           DISPLAY 'END'.",
    "       WORK-PARA-EXIT.",
    "           EXIT.",
)

_LOG = (
    "       LOG-IT.",
    "           DISPLAY WS-D.",
)


def _attrs(guarded: str = "MOVE 1 TO F4C") -> tuple[str, ...]:
    """A screen-attribute paragraph: each decision only sets a field."""
    return (
        "       SET-ATTRS.",
        "           PERFORM PROTECT-ALL THRU PROTECT-ALL-EXIT",
        "           IF FLG-1-BAD",
        "              MOVE DFHRED TO F1C",
        "           END-IF",
        "           IF FLG-2-BAD",
        "              MOVE DFHRED TO F2C",
        "           END-IF",
        "           EVALUATE TRUE",
        "              WHEN FLG-3-BAD",
        "              WHEN FLG-3-BLANK",
        "                 MOVE -1 TO F3L",
        "              WHEN FLG-4-BAD",
        "                 " + guarded,
        "              WHEN FLG-5-BAD",
        "                 MOVE -1 TO F5L",
        "              WHEN OTHER",
        "                 MOVE -1 TO F1L",
        "           END-EVALUATE",
        "           IF FLG-6-BAD",
        "              GO TO SET-ATTRS-EXIT",
        "           END-IF",
        "           IF FLG-7-BAD",
        "              SET ATTR-7-RED TO TRUE",
        "           END-IF.",
        "       SET-ATTRS-EXIT.",
        "           EXIT.",
        "       PROTECT-ALL.",
        "           MOVE DFHBMPRF TO F1A F2A F3A.",
        "       PROTECT-ALL-EXIT.",
        "           EXIT.",
    )


def _procedures(source: bytes) -> dict[str, xp.CobolProcedure]:
    return {p.name: p for p in xp.flagged_procedures("DEMO.cbl", source)}


def test_a_paragraph_whose_decisions_only_set_fields_is_flat() -> None:
    procs = _procedures(_program(*_MAIN, *_WORK, *_LOG, *_attrs()))
    attrs = procs["SET-ATTRS"]
    assert attrs.ccn >= 9
    # A PERFORM of a flat range, a GO TO its own exit: still only field sets.
    assert xp.flat(attrs)
    assert xp.refusal(attrs) == xp.REFUSED_FLAT
    assert not xp.flat(procs["WORK-PARA"])


@pytest.mark.parametrize(
    ("guarded", "flat"),
    [
        ("COMPUTE F4N = FUNCTION NUMVAL-C(F4I)", True),
        ("COMPUTE F4N = F4I * 2", False),
        ("PERFORM LOG-IT", False),
        ("EXIT PROGRAM", False),
    ],
)
def test_a_conversion_copies_a_field_and_arithmetic_or_a_call_is_logic(
    guarded: str, flat: bool
) -> None:
    procs = _procedures(_program(*_MAIN, *_WORK, *_LOG, *_attrs(guarded)))
    assert xp.flat(procs["SET-ATTRS"]) is flat


def test_an_unguarded_receive_before_the_field_copies_keeps_a_paragraph_flat() -> None:
    copies = [
        line
        for n in range(1, 10)
        for line in (
            f"           IF F{n}I = SPACES",
            f"              MOVE LOW-VALUES TO WS-F{n}",
            "           ELSE",
            f"              MOVE F{n}I TO WS-F{n}",
            "           END-IF",
        )
    ]
    receive = (
        "       READ-MAP.",
        "           EXEC CICS RECEIVE MAP('M1') INTO(MAPI) END-EXEC",
        *copies,
        "           .",
    )
    procs = _procedures(_program(*_MAIN, *_WORK, *_LOG, *receive, *_attrs()))
    assert xp.flat(procs["READ-MAP"])


def test_spans_hold_whole_statements_and_never_a_jump() -> None:
    work = _procedures(_program(*_MAIN, *_WORK, *_LOG, *_attrs()))["WORK-PARA"]
    spans = xp.paragraph_spans(work, set())
    assert spans
    lines = _program(*_MAIN, *_WORK, *_LOG, *_attrs()).decode().split("\n")
    goto = next(i for i, line in enumerate(lines, 1) if "GO TO WORK-PARA-EXIT" in line)
    for span in spans:
        assert not span.start_line <= goto <= span.end_line
        first = lines[span.start_line - 1].split()
        assert first[0] not in ("WHEN", "ELSE", "END-IF", "END-EVALUATE")


def test_the_new_paragraph_goes_after_one_control_never_runs_off() -> None:
    work = _procedures(_program(*_MAIN, *_WORK, *_LOG, *_attrs()))["WORK-PARA"]
    place = xp.placement(work)
    # The PERFORM THRU range returns at WORK-PARA-EXIT, and nothing falls into
    # or jumps past it: the nearest such boundary after the host.
    assert place is not None and place.after == "WORK-PARA-EXIT"


def test_no_safe_place_refuses_the_plan() -> None:
    # Control falls from each paragraph into the next, and none ends in a transfer.
    chain = ("       FIRST-PARA.", "           DISPLAY 'A'.", *_WORK[:-2], *_LOG)
    work = _procedures(_program(*chain))["WORK-PARA"]
    assert xp.refusal(work) == xp.REFUSED_PLACEMENT


def test_the_detector_writes_a_perform_plan() -> None:
    source = _program(*_MAIN, *_WORK, *_LOG, *_attrs())
    work = _procedures(source)["WORK-PARA"]
    ctx = RefactoringContext(
        file_path="DEMO.cbl",
        language="cobol",
        nloc=120,
        findings=[_Finding("complex_method", "WORK-PARA", work.start_line, 1.5)],
        function_analyses=list(_procedures(source).values()),
    )
    plans = [s for s in ExtractMethodDetector().detect(ctx) if s.target_symbol == "WORK-PARA"]
    assert len(plans) == 1
    body = plans[0].plan
    symbol = body["new_symbol"]
    assert symbol["kind"] == "paragraph" and symbol["params"] == [] and symbol["returns"] == []
    assert symbol["place_after"]["name"] == "WORK-PARA-EXIT"
    assert body["call_site"]["new_text"].startswith("PERFORM ")
    # The flat paragraph gets none, and says why.
    attrs_ctx = RefactoringContext(
        file_path="DEMO.cbl",
        language="cobol",
        nloc=120,
        findings=[_Finding("complex_method", "SET-ATTRS", _procedures(source)["SET-ATTRS"].start_line, 1.0)],
        function_analyses=list(_procedures(source).values()),
    )
    assert not [
        s for s in ExtractMethodDetector().detect(attrs_ctx) if s.target_symbol == "SET-ATTRS"
    ]


def test_opening_statements_that_end_in_goback_take_the_new_paragraph() -> None:
    # A COPY of procedure text after WORK-PARA-EXIT may fall into what follows,
    # so the one safe boundary is after the opening statements' GOBACK.
    source = _program(
        "           PERFORM WORK-PARA THRU WORK-PARA-EXIT",
        "           GOBACK.",
        *_WORK,
        "           COPY TRAILER.",
        *_LOG,
    )
    work = _procedures(source)["WORK-PARA"]
    place = xp.placement(work)
    assert place is not None and place.after == "DEMO"
    assert place.line == 8
