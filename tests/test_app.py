import json
import os
from pathlib import Path

import pytest
from support import TWO_MACHINES as MACHINES
from support import empty_lines, empty_text, wait_for
from textual.containers import VerticalScroll
from textual.content import Content
from textual.widgets import Footer, ListView, Static

from ssh_workbench.app import LinkBlock, SSHWorkbenchApp
from ssh_workbench.config import Link, Machine, parse_machines

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.usefixtures("no_external_actions", "no_app_connections"),
]

# None marks a row that is hidden: `links` is the links block, `links-none`
# the links row's value.
EXPECTED_DETAILS = (
    {
        "name": "Garden demo",
        "id": "garden-demo",
        "status": "· not checked",
        "connect": "alias · garden-demo-host",
        "key": None,
        "addresses": None,
        "links": "  Repository     https://example.com\n"
        "                 /garden.git\n"
        "  Documentation  https://example.com/garden\n"
        "                 /docs",
        "links-none": None,
    },
    {
        "name": "Studio box",
        "id": "studio-box",
        "status": "· not checked",
        "connect": "direct · studio@studio.example:2222",
        "key": "~/.ssh/id_ed25519_studio",
        "addresses": "studio.example\n192.0.2.40",
        "links": None,
        "links-none": "none",
    },
)


def details(app: SSHWorkbenchApp) -> dict[str, str | None]:
    """The label row and the five details rows; None for a hidden row."""
    shown: dict[str, str | None] = {
        field: str(app.query_one(f"#details-{field}", Static).content)
        for field in ("name", "id")
    }
    for row in ("status", "connect", "key", "addresses"):
        visible = app.query_one(f"#machine-{row}-row").display
        widget = app.query_one(f"#machine-{row}", Static)
        shown[row] = str(widget.content) if visible else None
    block = app.query_one("#machine-links", LinkBlock)
    lines = block.render().plain.split("\n")
    shown["links"] = (
        "\n".join(line.rstrip() for line in lines) if block.display else None
    )
    none = app.query_one("#machine-links-none", Static)
    shown["links-none"] = str(none.content) if none.display else None
    return shown


def links_laid_out(app: SSHWorkbenchApp) -> bool:
    """The links block is hidden or has its width. A hidden block has no size,
    and shown again it draws nothing until the next layout gives it one."""
    block = app.query_one("#machine-links", LinkBlock)
    return not block.display or block.size.width > 0


def empty_spans(app: SSHWorkbenchApp) -> list[tuple[int, str, str]]:
    """Every span on the empty screen: its line, its text and its style."""
    spans = []
    for number, line in enumerate(empty_lines(app)):
        content = line.content
        assert isinstance(content, Content)
        spans += [
            (number, content.plain[span.start : span.end], span.style)
            for span in content.spans
        ]
    return spans


GUIDE = "the user guide describes the format"
# The key A, styled like a footer key; nothing else on the screen is styled.
ADD_KEY = (0, "a", "$primary bold")


@pytest.mark.parametrize("size", [(80, 24), (120, 40), (60, 20)])
@pytest.mark.parametrize(
    ("machines", "lines", "spans"),
    [
        (
            None,
            ["no machine file selected", f"restart with --config PATH · {GUIDE}"],
            [],
        ),
        ([], ["no machines in this file yet · a to add"], [ADD_KEY]),
    ],
)
async def test_empty_states(
    machines, lines: list[str], spans: list, size: tuple[int, int]
) -> None:
    app = SSHWorkbenchApp(machines)
    async with app.run_test(size=size) as pilot:
        await pilot.pause()
        assert app.is_running
        assert app.title == "SSH Workbench"
        assert app.query_one("#empty-state", VerticalScroll).visible
        assert empty_text(app).split("\n") == lines
        assert empty_spans(app) == spans
        assert not app.query(ListView)
        await pilot.press("down", "tab", "up", "q")
        assert not app.is_running
        assert app.return_code == 0


async def test_no_config_screen_names_default_path() -> None:
    path = Path("fictional") / "odd\x1bname" / "machines.toml"
    app = SSHWorkbenchApp(None, config_path=path)
    async with app.run_test(size=(80, 24)) as pilot:
        await pilot.pause()
        assert empty_text(app).split("\n") == [
            "no machine file yet · a to add",
            "workbench creates the file at:",
            f"fictional{os.sep}odd\\x1bname{os.sep}machines.toml",
            f"or restart with --config PATH · {GUIDE}",
        ]
        assert empty_spans(app) == [ADD_KEY]


async def test_no_config_screen_without_default_path() -> None:
    app = SSHWorkbenchApp(None)
    async with app.run_test(size=(80, 24)) as pilot:
        await pilot.pause()
        content = empty_text(app)
        assert content == (
            f"no machine file selected\nrestart with --config PATH · {GUIDE}"
        )
        assert "None" not in content
        assert empty_spans(app) == []


async def test_empty_file_screen_names_the_file_without_config_hint() -> None:
    path = Path("fictional") / "odd\x1bname" / "[b]machines.toml"
    app = SSHWorkbenchApp([], config_path=path)
    async with app.run_test(size=(80, 24)) as pilot:
        await pilot.pause()
        content = empty_text(app)
        assert content.split("\n") == [
            "no machines in this file yet · a to add",
            f"fictional{os.sep}odd\\x1bname{os.sep}[b]machines.toml",
        ]
        assert "--config" not in content
        assert empty_spans(app) == [ADD_KEY]


async def test_initial_selection_order_and_keyboard_details() -> None:
    app = SSHWorkbenchApp(MACHINES)
    async with app.run_test(size=(80, 24)) as pilot:
        machine_list = app.query_one(ListView)
        assert app.focused is machine_list
        assert machine_list.index == 0
        assert str(app.query_one("#list-title", Static).content) == "machines"
        assert [str(widget.content) for widget in machine_list.query(Static)] == [
            "Garden demo",
            "Studio box",
        ]
        for index, key in [(0, "up"), (1, "down"), (1, "down"), (0, "up")]:
            await pilot.press(key)
            await wait_for(pilot, lambda: links_laid_out(app))
            assert machine_list.index == index
            assert machine_list.highlighted_child is machine_list.children[index]
            assert details(app) == EXPECTED_DETAILS[index]
        await pilot.press("tab")
        pane = app.query_one("#machine-details", VerticalScroll)
        assert app.focused is pane
        assert machine_list.index == 0
        assert app.query_one("#details-pane").has_class("-focused")
        assert not app.query_one("#list-pane").has_class("-focused")
        await pilot.press("shift+tab")
        assert app.focused is machine_list
        assert app.query_one("#list-pane").has_class("-focused")
        assert not app.query_one("#details-pane").has_class("-focused")


async def test_direct_machine_without_optional_fields_leaves_unset_rows_out() -> None:
    app = SSHWorkbenchApp([Machine("plain-box", "Plain", addresses=("plain.example",))])
    async with app.run_test(size=(80, 24)) as pilot:
        await pilot.pause()
        assert details(app) == {
            "name": "Plain",
            "id": "plain-box",
            "status": "· not checked",
            "connect": "direct · plain.example",
            "key": None,
            "addresses": "plain.example",
            "links": None,
            "links-none": "none",
        }
        assert app.query_one("#machine-key-row").region.height == 0
        assert app.query_one("#machine-links", LinkBlock).region.height == 0


# The link's name is the name without its line breaks, since a link name is
# one line; the third value is how the link shows it.
@pytest.mark.parametrize(
    ("name", "shown", "link_shown"),
    [
        ("[bold]Garden[/bold]", "[bold]Garden[/bold]", "[bold]Garden[/bold]"),
        (
            "[@click=app.quit]click[/] [link=https://example.com]link[/link]",
            "[@click=app.quit]click[/] [link=https://example.com]link[/link]",
            "[@click=app.quit]click[/] [link=https://example.com]link[/link]",
        ),
        (
            "Cafe\u0301 / 東京 / \U0001f331",
            "Cafe\u0301 / 東京 / \U0001f331",
            "Cafe\u0301 / 東京 / \U0001f331",
        ),
        ("row\nnext\r\t\b\0", r"row\nnext\r\t\x08\x00", r"rownext\t\x08\x00"),
        (
            "escape\x1b]8;;https://example.com\x07",
            r"escape\x1b]8;;https://example.com\x07",
            r"escape\x1b]8;;https://example.com\x07",
        ),
        ("C1\x85\x9b31m", r"C1\x85\x9b31m", r"C1\x9b31m"),
        (
            "direction\u202e\u2066\u200b\u2028",
            r"direction\u202e\u2066\u200b\u2028",
            r"direction\u202e\u2066\u200b",
        ),
    ],
)
async def test_names_are_literal_and_controls_are_visible(
    name: str, shown: str, link_shown: str
) -> None:
    link = "".join(name.splitlines())
    machines = parse_machines(
        'schema_version = 2\n[[machines]]\nid = "literal-demo"\n'
        f"name = {json.dumps(name, ensure_ascii=False)}\n"
        'alias = "literal-demo-host"\n'
        '[[machines.links]]\nname = "[bold]Repo[/bold]"\n'
        'url = "https://example.com/[bold]repo[/bold]"\n'
        f"[[machines.links]]\nname = {json.dumps(link, ensure_ascii=False)}\n"
        'url = "https://example.com/[link=docs]"\n'
    )
    app = SSHWorkbenchApp(machines)
    async with app.run_test(size=(80, 24)) as pilot:
        widgets = [
            app.query_one(ListView).query_one(Static),
            app.query_one("#details-name", Static),
        ]
        for widget in widgets:
            rendered = widget.render()
            assert isinstance(rendered, Content)
            assert rendered.plain == shown
            assert not rendered.spans
        rendered = app.query_one("#machine-links", LinkBlock).render()
        assert isinstance(rendered, Content)
        lines = rendered.plain.split("\n")
        # Each name starts its link's first line, literal, cut to the 20-cell
        # column; the URL column holds both URLs, literal and in order.
        firsts = [line for line in lines if not line.startswith("      ")]
        assert len(firsts) == 2
        names = [line[2 : line.index("  https://")].rstrip() for line in firsts]
        assert names == [
            "[bold]Repo[/bold]",
            str(Content(link_shown).truncate(20, ellipsis=True)),
        ]
        assert "".join(line.split()[-1] for line in lines) == (
            "https://example.com/[bold]repo[/bold]https://example.com/[link=docs]"
        )
        assert not rendered.spans
        await pilot.click("#details-name")
        app.query_one("#machine-details", VerticalScroll).scroll_to_widget(
            app.query_one("#machine-links"), animate=False
        )
        await pilot.pause()
        await pilot.click("#machine-links")
        await pilot.press("enter")
        assert app.is_running
        assert machines[0].name == name
        assert app.machines[0] is machines[0]


@pytest.mark.parametrize("size", [(80, 24), (120, 40), (60, 20)])
async def test_long_values_wrap_scroll_and_reset(size: tuple[int, int]) -> None:
    long_machine = Machine(
        "long-demo-" + "x" * 120,
        "Long 東京 " * 50,
        alias="demo-" + "host" * 100,
        links=(
            Link("Repository", "https://example.com/" + "path/" * 150),
            Link("Documentation", "https://example.com/" + "docs/" * 150),
        ),
    )
    app = SSHWorkbenchApp([long_machine, MACHINES[1]])
    async with app.run_test(size=size) as pilot:
        await pilot.pause()
        machine_list = app.query_one(ListView)
        pane = app.query_one("#machine-details", VerticalScroll)
        footer = app.query_one(Footer)
        assert app.screen.region.contains_region(machine_list.region)
        assert app.screen.region.contains_region(pane.region)
        assert app.screen.region.contains_region(footer.region)
        assert machine_list.region.right <= pane.region.x
        assert pane.region.bottom <= footer.region.y
        assert pane.max_scroll_x == 0
        assert pane.max_scroll_y > 0
        block_text = app.query_one("#machine-links", LinkBlock).render().plain
        assert "".join(block_text.split()).endswith(
            "https://example.com/" + "docs/" * 150
        )
        await pilot.press("tab", "down", "pagedown")
        await pilot.wait_for_scheduled_animations()
        assert app.focused is pane
        assert pane.scroll_y > 0
        await pilot.press("end")
        await pilot.wait_for_scheduled_animations()
        assert pane.scroll_y == pane.max_scroll_y
        await pilot.press("shift+tab", "down")
        await pilot.pause()
        assert machine_list.index == 1
        assert pane.scroll_y == 0
        assert str(app.query_one("#details-name", Static).content) == "Studio box"
        await pilot.resize_terminal(80, 24)
        assert app.is_running


async def test_new_selection_resets_details_scroll_before_the_next_frame() -> None:
    machines = [
        Machine(
            f"long-demo-{number}",
            f"Long demo {number}",
            alias=f"long-demo-{number}-host",
            links=(Link("Documentation", "https://example.com/" + "docs/" * 150),),
        )
        for number in (1, 2)
    ]
    app = SSHWorkbenchApp(machines)
    async with app.run_test(size=(80, 24)) as pilot:
        await pilot.pause()
        pane = app.query_one("#machine-details", VerticalScroll)
        pane.scroll_end(animate=False, immediate=True)
        assert pane.scroll_y > 0
        machine_list = app.query_one(ListView)
        machine_list.index = 1
        # Called directly, not through a key press, so nothing is awaited and
        # no screen refresh can run before the asserts.
        app.on_list_view_highlighted(
            ListView.Highlighted(machine_list, machine_list.highlighted_child)
        )
        assert pane.scroll_y == 0
        assert str(app.query_one("#details-name", Static).content) == "Long demo 2"


async def test_many_machines_keep_keyboard_selection_visible() -> None:
    machines = [
        Machine(f"demo-{i}", f"Demo {i}", alias=f"demo-{i}-host") for i in range(35)
    ]
    app = SSHWorkbenchApp(machines)
    async with app.run_test(size=(80, 24)) as pilot:
        await pilot.press(*(["down"] * 34))
        machine_list = app.query_one(ListView)
        assert machine_list.index == 34
        assert machine_list.scroll_y > 0
        assert str(app.query_one("#details-id", Static).content) == "demo-34"
        assert machine_list.scrollable_content_region.contains_region(
            machine_list.highlighted_child.region
        )


@pytest.mark.parametrize("key", ["q", "ctrl+q"])
@pytest.mark.parametrize("machines", [None, [], MACHINES])
async def test_keyboard_exit_is_clean(key: str, machines) -> None:
    app = SSHWorkbenchApp(machines)
    async with app.run_test() as pilot:
        if machines:
            await pilot.press("tab")
        await pilot.press(key)
        assert not app.is_running
        assert app.return_code == 0
