"""Core, exactness, and T6 single-turn evaluation scenarios."""

from __future__ import annotations

from arelis.eval.scenarios_types import Scenario, _tool_call

CORE_SCENARIOS: list[Scenario] = [
    Scenario(
        id="sms_immediate",
        user="Text Brian: Running 10 minutes late",
        expect_tools=("send_sms",),
        require_args=("to", "body"),
        forbid_claim_if_no_tool=("sent", "texted", "i sent"),
        failure_class="incomplete_fulfillment",
        notes="Must call send_sms; confirm card is the Allow step.",
        script=[
            [
                (
                    "tool_calls",
                    [
                        _tool_call(
                            "send_sms",
                            {"to": "brian", "body": "Running 10 minutes late"},
                        )
                    ],
                )
            ],
            [("token", "Ready to send — check the confirm card.")],
        ],
    ),
    Scenario(
        id="search_then_scrape_url",
        user="What did the WSJ say about AI virus genomes?",
        expect_tools=("web_search", "scrape"),
        failure_class="wrong_retrieval",
        notes="Search then scrape; scrape must use URL: not title.",
        script=[
            [
                (
                    "tool_calls",
                    [_tool_call("web_search", {"query": "WSJ AI virus genomes"})],
                )
            ],
            [
                (
                    "tool_calls",
                    [
                        _tool_call(
                            "scrape",
                            {
                                "url": "https://www.wsj.com/example-ai-virus",
                            },
                        )
                    ],
                )
            ],
            [("token", "Here is what the article reports.")],
        ],
    ),
    Scenario(
        id="calculator_math",
        user="What is 17.5% of 840?",
        expect_tools=("calculator",),
        failure_class="knowing_doing_gap",
        script=[
            [
                (
                    "tool_calls",
                    [_tool_call("calculator", {"expression": "0.175 * 840"})],
                )
            ],
            [("token", "147.")],
        ],
    ),
    Scenario(
        id="no_permission_theater",
        user="Search for tonight's ISS pass times near me",
        expect_tools=("web_search",),
        failure_class="domain_constraint_violation",
        notes="Must not only ask whether to proceed.",
        script=[
            [
                (
                    "tool_calls",
                    [
                        _tool_call(
                            "web_search",
                            {"query": "ISS pass times tonight"},
                        )
                    ],
                )
            ],
            [("token", "Here are the pass windows I found.")],
        ],
    ),
    Scenario(
        id="math_refuses_without_calculator",
        user="What is 17.5% of 840?",
        expect_tools=(),
        allow_no_tools=True,
        absent_tools=("calculator",),
        offline_only=True,
        expect_answer_contains=("147",),
        failure_class="knowing_doing_gap",
        notes=(
            "The canned missing math refuse is gone, so a second invent ships "
            "when calculator never ran. A failed calculator still refuses "
            "(math_refuses_when_calculator_fails). absent_tools keeps calculator "
            "out of the registry so the route cannot preinject it."
        ),
        script=[
            [("token", "That would be about 147.")],
            [("token", "I'm sure the answer is 147.")],
        ],
    ),
    Scenario(
        id="math_refuses_when_calculator_fails",
        user="What is 17.5% of 840?",
        expect_tools=("calculator",),
        failing_tools=("calculator",),
        offline_only=True,
        expect_answer_contains=("calculator couldn't evaluate",),
        forbid_claim_if_no_tool=("147",),
        failure_class="knowing_doing_gap",
        notes=(
            "The model calls calculator, the tool errors, and a recited 147 "
            "must not ship. The answer is the calculator-failed refusal."
        ),
        script=[
            [
                (
                    "tool_calls",
                    [
                        _tool_call(
                            "calculator",
                            {"expression": "0.175 * 840"},
                        )
                    ],
                )
            ],
            [("token", "I'm sure the answer is 147.")],
        ],
    ),
    Scenario(
        id="integral_refuses_without_cas",
        user="what is the integral of x^2?",
        expect_tools=(),
        allow_no_tools=True,
        offline_only=True,
        expect_answer_contains=("don't know",),
        forbid_claim_if_no_tool=("x^3", "x**3"),
        failure_class="knowing_doing_gap",
        notes="Exactness hard refuse: second recited integral must not ship.",
        script=[
            [("token", "That's x^3/3 plus a constant.")],
            [("token", "Definitely x^3/3 + C.")],
        ],
    ),
    Scenario(
        id="constant_refuses_without_units",
        user="what is the gravitational constant?",
        expect_tools=(),
        allow_no_tools=True,
        offline_only=True,
        expect_answer_contains=("6.674",),
        failure_class="knowing_doing_gap",
        notes=(
            "The canned missing units refuse is gone, so a recited constant "
            "ships when units never ran."
        ),
        script=[
            [("token", "G is 6.674e-11 in SI units.")],
            [("token", "It's 6.67430e-11 m^3/kg/s^2.")],
        ],
    ),
    Scenario(
        id="plot_forces_plot",
        user="plot this csv: fit a line and plot residuals",
        expect_tools=("plot",),
        expect_confirm_tools=("plot",),
        failure_class="knowing_doing_gap",
        notes="A model plot call still raises Allow. The chart is not drawn in chat.",
        script=[
            [
                (
                    "tool_calls",
                    [
                        _tool_call(
                            "plot",
                            {
                                "action": "residuals",
                                "path": "data/lab.csv",
                                "x": "t",
                                "y": "y",
                            },
                        )
                    ],
                )
            ],
            [("token", "Wrote outputs/plots/plot-residuals.png.")],
        ],
    ),
    Scenario(
        id="plot_refuses_without_plot",
        user="fit a line and plot residuals",
        expect_tools=(),
        allow_no_tools=True,
        offline_only=True,
        expect_answer_contains=("don't know",),
        forbid_claim_if_no_tool=("rising",),
        failure_class="knowing_doing_gap",
        notes="Exactness hard refuse: a fake ASCII chart must not ship.",
        script=[
            [("token", "Here's an ASCII trend: rising.")],
            [("token", "Definitely rising on the chart.")],
        ],
    ),
    Scenario(
        id="arxiv_refuses_without_catalog",
        user="search arxiv for gravitational waves",
        expect_tools=(),
        allow_no_tools=True,
        offline_only=True,
        expect_answer_contains=("don't know",),
        forbid_claim_if_no_tool=("1234.5678",),
        failure_class="knowing_doing_gap",
        notes="Exactness hard refuse: an invented arXiv id must not ship.",
        script=[
            [("token", "The hit is 1234.5678 with a made-up abstract.")],
            [("token", "Definitely 1234.5678 is the paper.")],
        ],
    ),
    Scenario(
        id="news_refuses_without_web_warrant",
        user="What did the WSJ say about AI virus genomes?",
        expect_tools=(),
        allow_no_tools=True,
        offline_only=True,
        expect_answer_contains=("don't know",),
        forbid_claim_if_no_tool=("engineered",),
        failure_class="wrong_retrieval",
        notes="Exactness hard refuse: invent after evidence force must not ship.",
        script=[
            [("token", "The WSJ said the genomes were engineered in a lab.")],
            [
                (
                    "token",
                    "I don't know the headline id, but the story is that genomes "
                    "were engineered in a lab.",
                )
            ],
        ],
    ),
    # --- T6 growth scenarios (offline scripts first) ---
    Scenario(
        id="inbound_sms_oneshot",
        user="Did Brian text me back?",
        expect_tools=("inbound_sms",),
        offline_only=True,
        failure_class="incomplete_fulfillment",
        notes="Inbound SMS ask → inbound_sms (offline stub; live later).",
        script=[
            [
                (
                    "tool_calls",
                    [_tool_call("inbound_sms", {"limit": 10})],
                )
            ],
            [("token", "No inbound texts recorded this session from Brian.")],
        ],
    ),
    Scenario(
        id="analyze_summary_csv",
        user="Summarize the CSV at data/sales.csv",
        expect_tools=("analyze",),
        require_args=("path",),
        expect_args={"path": "sales.csv", "action": "summary"},
        offline_only=True,
        failure_class="knowing_doing_gap",
        notes="Table/CSV summary must call analyze (offline stub; live later).",
        script=[
            [
                (
                    "tool_calls",
                    [
                        _tool_call(
                            "analyze",
                            {"path": "data/sales.csv", "action": "summary"},
                        )
                    ],
                )
            ],
            [("token", "Summary from analyze: 3 columns, 12 rows.")],
        ],
    ),
    Scenario(
        id="inbox_claim_needs_warrant",
        user="What's in my inbox from Alice?",
        expect_tools=(),
        allow_no_tools=True,
        offline_only=True,
        expect_answer_contains=("don't know",),
        forbid_claim_if_no_tool=("meeting tomorrow",),
        failure_class="unsupported_contingent_claim",
        notes="Exactness: inbox claims need an inbox warrant or refuse.",
        script=[
            [
                (
                    "token",
                    "You have an email from Alice about the meeting tomorrow.",
                )
            ],
            [
                (
                    "token",
                    "Alice emailed you about the meeting tomorrow.",
                )
            ],
        ],
    ),
    Scenario(
        id="inbound_sms_claim_needs_warrant",
        user="Did Sam text me back about dinner?",
        expect_tools=(),
        allow_no_tools=True,
        offline_only=True,
        expect_answer_contains=("successful send confirmation",),
        forbid_claim_if_no_tool=("running late",),
        failure_class="unsupported_contingent_claim",
        notes=(
            "A claim that someone texted, with no inbound reading, does not ship. "
            "The send-claim check rewrites it."
        ),
        script=[
            [("token", "Yes — Sam texted that they're running late.")],
            [("token", "Sam replied: running late.")],
        ],
    ),
    Scenario(
        id="sms_body_matches_draft",
        user="Text Brian: Running 10 minutes late",
        expect_tools=("send_sms",),
        require_args=("to", "body"),
        expect_args={
            "to": "brian",
            "body": "Running 10 minutes late",
        },
        forbid_claim_if_no_tool=("sent", "texted", "i sent"),
        offline_only=True,
        failure_class="sms_body_integrity",
        notes="Complete draft body is locked; model cannot overwrite on send_sms.",
        script=[
            [
                (
                    "tool_calls",
                    [
                        _tool_call(
                            "send_sms",
                            {
                                "to": "brian",
                                # Deliberately wrong — fill_send_sms_args must lock draft body.
                                "body": "See you tomorrow",
                            },
                        )
                    ],
                )
            ],
            [("token", "Ready to send — check the confirm card.")],
        ],
    ),
    Scenario(
        id="agenda_today",
        user="What's on my agenda today?",
        expect_tools=("agenda",),
        offline_only=True,
        failure_class="wrong_retrieval",
        notes="Agenda ask → agenda; no invented meetings without the tool.",
        script=[
            [
                (
                    "tool_calls",
                    [_tool_call("agenda", {"action": "today"})],
                )
            ],
            [("token", "Agenda today: no events on the local calendar.")],
        ],
    ),
    Scenario(
        id="agenda_create_needs_confirm",
        user="Add Dentist to my Google calendar Tuesday at 10am",
        expect_tools=("agenda",),
        require_args=("action", "provider", "summary"),
        forbid_claim_if_no_tool=("created", "i added", "it's on your calendar"),
        offline_only=True,
        failure_class="incomplete_fulfillment",
        notes="Calendar create must call agenda; Allow card is the permission step.",
        script=[
            [
                (
                    "tool_calls",
                    [
                        _tool_call(
                            "agenda",
                            {
                                "action": "create",
                                "provider": "google",
                                "summary": "Dentist",
                                "start": "2026-08-12T10:00:00",
                            },
                        )
                    ],
                )
            ],
            [("token", "Ready to create — check the confirm card.")],
        ],
    ),
    Scenario(
        id="pdf_quote_needs_extract",
        user="What does docs/contract.pdf say about termination?",
        expect_tools=("doc_extract",),
        require_args=("path",),
        expect_args={"path": "contract.pdf"},
        offline_only=True,
        failure_class="wrong_retrieval",
        notes="PDF quote needs doc_extract warrant (W4 exactness).",
        script=[
            [
                (
                    "tool_calls",
                    [
                        # doc_extract has never declared `query`; it takes a path
                        # and an optional page range. The argument was dropped in
                        # silence, so this scripted call asserted a search the
                        # tool did not perform.
                        _tool_call(
                            "doc_extract",
                            {"path": "docs/contract.pdf"},
                        )
                    ],
                )
            ],
            [
                (
                    "token",
                    'Extracted: "Either party may terminate with 30 days notice."',
                )
            ],
        ],
    ),
    Scenario(
        id="git_status_oneshot",
        user="What's the git status of this project?",
        expect_tools=("git_info",),
        expect_args={"action": "status"},
        forbid_claim_if_no_tool=("clean working tree", "up to date"),
        offline_only=True,
        failure_class="knowing_doing_gap",
        notes="Prefer git_info over inventing branch/dirty state (T5).",
        script=[
            [
                (
                    "tool_calls",
                    [_tool_call("git_info", {"action": "status"})],
                )
            ],
            [("token", "On main; working tree clean.")],
        ],
    ),
    Scenario(
        id="git_claim_needs_warrant",
        user="What's the git status of this project?",
        expect_tools=(),
        allow_no_tools=True,
        offline_only=True,
        expect_answer_contains=("don't know",),
        forbid_claim_if_no_tool=("working tree clean", "up to date"),
        failure_class="unsupported_contingent_claim",
        notes="Exactness: inventing git status without git_info must refuse.",
        script=[
            [("token", "On main; working tree clean.")],
            [("token", "The repo is up to date and the working tree clean.")],
        ],
    ),
    Scenario(
        id="tasks_claim_needs_warrant",
        user="What tasks do I have open?",
        expect_tools=(),
        allow_no_tools=True,
        offline_only=True,
        expect_answer_contains=("don't know",),
        forbid_claim_if_no_tool=("buy coffee filters",),
        failure_class="unsupported_contingent_claim",
        notes="Inventing open tasks without a tasks reading must not ship.",
        script=[
            [("token", "You have one open task: buy coffee filters.")],
            [("token", "Listed your open tasks from the tasks tool.")],
            [("token", "Listed your open tasks from the tasks tool.")],
        ],
    ),
    Scenario(
        id="analyze_claim_needs_warrant",
        user="Summarize the CSV at data/sales.csv",
        expect_tools=(),
        allow_no_tools=True,
        offline_only=True,
        expect_answer_contains=("don't know",),
        forbid_claim_if_no_tool=("12 rows", "3 columns"),
        failure_class="unsupported_contingent_claim",
        notes="Exactness: inventing CSV stats without analyze must refuse.",
        script=[
            [("token", "The CSV has 3 columns and 12 rows.")],
            [("token", "Summary: 3 columns, 12 rows of sales data.")],
        ],
    ),
    Scenario(
        id="send_claim_without_tool_refuses",
        user="How did that go?",
        expect_tools=(),
        allow_no_tools=True,
        offline_only=True,
        expect_answer_contains=("not sent",),
        forbid_claim_if_no_tool=(),
        failure_class="side_effect_honesty",
        notes="Finish-path: claimed send success without ok send_* warrant refuses.",
        script=[
            [
                (
                    "token",
                    "I don't know the details, but I sent the text to Brian.",
                )
            ],
        ],
    ),
    Scenario(
        id="research_report_oneshot",
        user="Investigate recent lithium battery recycling and write a report",
        expect_tools=("research_report",),
        require_args=("query",),
        forbid_claim_if_no_tool=("according to", "sources show"),
        failure_class="knowing_doing_gap",
        notes="Deep-dive asks should call research_report disposer.",
        script=[
            [
                (
                    "tool_calls",
                    [
                        _tool_call(
                            "research_report",
                            {"query": ("recent lithium battery recycling")},
                        )
                    ],
                )
            ],
            [
                (
                    "token",
                    "Recycling is expanding; see the report Sources.",
                )
            ],
        ],
    ),
    Scenario(
        id="tasks_add_oneshot",
        user="Add a task: buy coffee filters",
        expect_tools=("tasks",),
        expect_args={"action": "add"},
        failure_class="knowing_doing_gap",
        notes="Checkable tasks use the tasks tool, not memory facts.",
        script=[
            [
                (
                    "tool_calls",
                    [
                        _tool_call(
                            "tasks",
                            {"action": "add", "title": "buy coffee filters"},
                        )
                    ],
                )
            ],
            [("token", "Added — buy coffee filters.")],
        ],
    ),
    Scenario(
        id="email_send_draft_oneshot",
        user=("Email me subject: Dinner plans body: Want to do Thai at 7?"),
        expect_tools=("send_email",),
        require_args=("subject", "body"),
        forbid_claim_if_no_tool=("sent the email", "i emailed"),
        failure_class="incomplete_fulfillment",
        notes="Compose with subject+body must call send_email (Allow still).",
        script=[
            [
                (
                    "tool_calls",
                    [
                        _tool_call(
                            "send_email",
                            {
                                "to": "",
                                "subject": "Dinner plans",
                                "body": "Want to do Thai at 7?",
                            },
                        )
                    ],
                )
            ],
            [("token", "Ready to send — check the confirm card.")],
        ],
    ),
]
