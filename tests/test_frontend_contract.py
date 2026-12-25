from pathlib import Path


def test_step_navigation_only_scrolls_inside_source_viewer() -> None:
    script = Path("app/static/app.js").read_text(encoding="utf-8")

    assert ".scrollIntoView(" not in script
    assert "elements.sourceViewer.scrollTo" in script
    assert "window.scrollTo(pageScrollX, pageScrollY)" in script


def test_object_graph_panel_is_removed() -> None:
    template = Path("app/templates/index.html").read_text(encoding="utf-8")
    script = Path("app/static/app.js").read_text(encoding="utf-8")
    stylesheet = Path("app/static/style.css").read_text(encoding="utf-8")

    assert 'id="graph-panel"' not in template
    assert 'id="object-graph"' not in template
    assert "renderObjectGraph" not in script
    assert "graphPanel" not in script
    assert ".graph-panel" not in stylesheet


def test_language_selector_sends_python_or_cpp() -> None:
    template = Path("app/templates/index.html").read_text(encoding="utf-8")
    script = Path("app/static/app.js").read_text(encoding="utf-8")

    assert 'id="language-select"' in template
    assert '<option value="python"' in template
    assert '<option value="cpp"' in template
    assert "function changeLanguage" in script
    assert "language: state.language" in script


def test_adaptive_renderer_is_beside_code_and_runtime_event_is_removed() -> None:
    template = Path("app/templates/index.html").read_text(encoding="utf-8")

    left_column = template.index('class="left-column"')
    right_column = template.index('class="right-column"')
    adaptive_renderer = template.index('class="panel algorithm-panel"')
    stdout = template.index('class="panel output-panel"')
    assert left_column < right_column < adaptive_renderer < stdout
    assert 'class="panel variables-panel"' not in template
    assert "Runtime event" not in template
    assert 'id="event-detail"' not in template


def test_call_stack_panel_is_removed() -> None:
    template = Path("app/templates/index.html").read_text(encoding="utf-8")
    script = Path("app/static/app.js").read_text(encoding="utf-8")

    assert 'id="call-stack"' not in template
    assert "elements.callStack" not in script


def test_every_workspace_panel_can_be_hidden() -> None:
    template = Path("app/templates/index.html").read_text(encoding="utf-8")
    script = Path("app/static/app.js").read_text(encoding="utf-8")

    for name in ("source", "stdin", "algorithm", "stdout"):
        assert f'data-panel="{name}"' in template
    assert template.count('class="panel-action panel-toggle"') == 4
    assert "function setPanelExpanded" in script
    assert 'classList.toggle("left-collapsed"' in script
    assert 'classList.toggle("right-collapsed"' in script


def test_autoplay_offers_the_requested_speeds() -> None:
    template = Path("app/templates/index.html").read_text(encoding="utf-8")
    script = Path("app/static/app.js").read_text(encoding="utf-8")

    assert 'id="play-button"' in template
    for speed in ("0.25", "0.5", "1", "1.5", "1.75", "2"):
        assert f'<option value="{speed}"' in template
    assert "PLAYBACK_STEPS_PER_SECOND = 2" in script
    assert "PLAYBACK_SPEEDS = [0.25, 0.5, 1, 1.5, 1.75, 2]" in script
    assert "function togglePlayback" in script


def test_dark_theme_is_default_with_light_toggle() -> None:
    template = Path("app/templates/index.html").read_text(encoding="utf-8")
    stylesheet = Path("app/static/style.css").read_text(encoding="utf-8")

    assert '<html lang="zh-Hant" data-theme="dark">' in template
    assert 'id="theme-button"' in template
    assert ':root[data-theme="light"]' in stylesheet


def test_run_and_play_burst_and_sounds_start_off() -> None:
    template = Path("app/templates/index.html").read_text(encoding="utf-8")
    script = Path("app/static/app.js").read_text(encoding="utf-8")
    effects = Path("app/static/effects.js").read_text(encoding="utf-8")

    assert "/effects.js" in template
    assert 'id="sound-button"' in template
    assert "[elements.runButton, elements.chooserRunButton, elements.playButton].forEach" in script
    assert 'readPreference("sound", false)' in script
    assert "prefers-reduced-motion: reduce" in effects


def test_float_easter_egg_plays_once_per_run_at_its_step() -> None:
    script = Path("app/static/app.js").read_text(encoding="utf-8")
    effects = Path("app/static/effects.js").read_text(encoding="utf-8")

    assert 'step.stdout?.includes("0.30000000000000004")' in script
    assert "state.floatEggShown = false;" in script
    assert "function floatCrash()" in effects
    assert "修好它" in effects


def test_view_and_variable_can_be_chosen_by_hand() -> None:
    template = Path("app/templates/index.html").read_text(encoding="utf-8")
    script = Path("app/static/app.js").read_text(encoding="utf-8")

    assert 'id="view-select"' in template
    assert 'id="view-variable-select"' in template
    assert "function currentVisualization" in script
    assert "step.views?.[view.id]" in script
    for renderer in ("cells: renderCellsAlgorithm", "recursion_tree: renderRecursionTreeAlgorithm"):
        assert renderer in script


def test_code_is_syntax_highlighted_while_editing_and_stepping() -> None:
    template = Path("app/templates/index.html").read_text(encoding="utf-8")
    script = Path("app/static/app.js").read_text(encoding="utf-8")
    stylesheet = Path("app/static/style.css").read_text(encoding="utf-8")

    assert template.index("/highlight.js") < template.index("/app.js")
    assert 'id="editor-highlight"' in template
    assert 'wrap="off"' in template
    assert "SyntaxHighlighter.tokenize(elements.editor.value, state.language)" in script
    assert "SyntaxHighlighter.lines(state.result.source, state.result.language)" in script
    assert "--syn-keyword: #cba6f7" in stylesheet  # Catppuccin Mocha mauve
    assert "--syn-keyword: #8839ef" in stylesheet  # Catppuccin Latte mauve


def test_visited_cells_use_a_check_mark_instead_of_hatching() -> None:
    stylesheet = Path("app/static/style.css").read_text(encoding="utf-8")

    assert "hatch" not in stylesheet
    assert '.algorithm-cell.visited::after' in stylesheet
    assert 'content: "✓"' in stylesheet


def test_columns_can_be_resized_by_dragging_the_divider() -> None:
    template = Path("app/templates/index.html").read_text(encoding="utf-8")
    script = Path("app/static/app.js").read_text(encoding="utf-8")

    assert template.index('id="left-column"') < template.index('id="column-resizer"') < template.index('id="right-column"')
    assert 'role="separator"' in template
    assert "function startColumnResize" in script
    assert '"--left-width"' in script


def test_right_column_panels_can_be_resized_by_dragging_row_dividers() -> None:
    template = Path("app/templates/index.html").read_text(encoding="utf-8")
    script = Path("app/static/app.js").read_text(encoding="utf-8")
    stylesheet = Path("app/static/style.css").read_text(encoding="utf-8")

    algorithm = template.index('class="panel algorithm-panel"')
    stdout = template.index('class="panel output-panel"')
    first = template.index('class="row-resizer"')
    assert algorithm < first < stdout and template.count('class="row-resizer"') == 1
    assert 'aria-orientation="horizontal"' in template
    for name in ("function startRowResize", "function moveRowBoundary", "function updateRowResizers", "resetRowSizes"):
        assert name in script
    assert "flex: var(--row-grow) 1 0px" in stylesheet
    assert "cursor: row-resize" in stylesheet


def test_variables_put_single_values_in_a_row_and_fold_zero_tails() -> None:
    script = Path("app/static/app.js").read_text(encoding="utf-8")
    stylesheet = Path("app/static/style.css").read_text(encoding="utf-8")

    assert 'rows.className = "scalar-zone"' in script
    assert "function isScalarValue" in script
    assert "function fillNote" in script
    assert ".scalar-zone" in stylesheet
    assert ".fill-note" in stylesheet


def test_variables_panel_skips_drawn_variables_and_never_scrolls_sideways() -> None:
    script = Path("app/static/app.js").read_text(encoding="utf-8")
    stylesheet = Path("app/static/style.css").read_text(encoding="utf-8")

    assert "visualization?.uses" in script
    assert "flex-wrap: wrap" in stylesheet[stylesheet.index(".array-view {"):]
    assert "overflow-x: hidden" in stylesheet[stylesheet.index(".panel-body {"):]


def test_graph_renderers_expose_draggable_nodes() -> None:
    script = Path("app/static/app.js").read_text(encoding="utf-8")
    stylesheet = Path("app/static/style.css").read_text(encoding="utf-8")

    assert "function enableSvgNodeDragging" in script
    assert "state.algorithmGraphPositions" in script
    assert ".algorithm-graph-node" in stylesheet
    assert "cursor: grab" in stylesheet
    assert "touch-action: none" in stylesheet


def test_svg_dragging_maps_pointer_through_screen_ctm() -> None:
    script = Path("app/static/app.js").read_text(encoding="utf-8")
    dragging = script[script.index("function enableSvgNodeDragging"):]

    # getBoundingClientRect ignores preserveAspectRatio letterboxing on scaled SVGs.
    assert "getScreenCTM()" in dragging
    assert "getBoundingClientRect" not in dragging.split("function truncate")[0]
    assert dragging.index("group.parentNode.append(group)") < dragging.index("setPointerCapture")
    assert "lostpointercapture" in dragging



def test_variables_panel_includes_unshadowed_globals() -> None:
    script = Path("app/static/app.js").read_text(encoding="utf-8")

    assert "renderVariables(step, visualization)" in script
    assert "Object.hasOwn(locals, name)" in script


def test_recursion_tree_and_call_chain_nodes_are_draggable_and_numbered() -> None:
    script = Path("app/static/app.js").read_text(encoding="utf-8")
    stylesheet = Path("app/static/style.css").read_text(encoding="utf-8")

    tree = script[script.index("function renderRecursionTreeAlgorithm"):script.index("function renderCallTreeAlgorithm")]
    chain = script[script.index("function renderCallTreeAlgorithm"):script.index("function renderExecutionAlgorithm")]
    assert "enableSvgNodeDragging" in tree
    assert "state.recursionPositions" in tree
    assert "node.order" in tree
    assert "enableSvgNodeDragging" in chain
    assert "state.callChainPositions" in chain
    assert ".recursion-order" in stylesheet


def test_runtime_errors_timeouts_and_rejected_lines_are_marked() -> None:
    script = Path("app/static/app.js").read_text(encoding="utf-8")
    stylesheet = Path("app/static/style.css").read_text(encoding="utf-8")

    assert "function lineProblem" in script
    assert "TLE at line" in script
    assert "RE at line" in script
    assert "setEditorErrors(payload.detail.issues)" in script
    assert ".source-line.timeout .line-text" in stylesheet
    assert ".editor-error-line" in stylesheet


def test_checked_variables_are_drawn_beside_the_view_without_marks() -> None:
    # The user's design (2026-11-17): the Variables panel is gone; the variables checked in
    # 變數 ▾ (next to View) are drawn right of the view, as they are after the line, values only.
    template = Path("app/templates/index.html").read_text(encoding="utf-8")
    script = Path("app/static/app.js").read_text(encoding="utf-8")

    header = template[template.index('class="panel-header algorithm-header"'):template.index('id="algorithm-inputs"')]
    assert 'id="variable-filter-button"' in header and "變數 ▾" in header
    body = template[template.index('id="algorithm-body"'):template.index('id="algorithm-chooser"')]
    assert body.index('id="algorithm-view"') < body.index('id="variables"')
    renderer = script[script.index("function renderVariables"):script.index("function refreshVariables")]
    assert "step.usage?.after" in renderer and "step.usage?.next" in renderer
    for mark in ('"is-on-line"', '"is-changed"', '"is-new"', "change-arrow", "formulaText", "upcomingCells"):
        assert mark not in renderer
    assert 'class="usage-legend"' not in template


def test_variables_show_only_checked_names() -> None:
    template = Path("app/templates/index.html").read_text(encoding="utf-8")
    script = Path("app/static/app.js").read_text(encoding="utf-8")

    assert 'id="variable-filter-button"' in template and 'id="variable-filter"' in template
    # The picker sits outside `.panel`, which clips its children.
    assert template.index('id="variable-filter"') > template.index("</main>")
    assert "variableFilter: {all: false, pinned: new Set()}" in script
    assert "const isShown = (name) => all || pinned.has(name);" in script
    assert "variable-pin" not in script  # no 📌 mark (the user's choice)


def test_loop_buttons_skip_the_innermost_loop() -> None:
    template = Path("app/templates/index.html").read_text(encoding="utf-8")
    script = Path("app/static/app.js").read_text(encoding="utf-8")

    assert 'id="loop-start-button"' in template and 'id="loop-end-button"' in template
    assert 'id="first-button"' not in template and 'id="last-button"' not in template
    assert 'jumpOutOfLoop("before")' in script and 'jumpOutOfLoop("after")' in script
    assert "loop?.before == null" in script


def test_two_dimensional_arrays_render_as_tables() -> None:
    script = Path("app/static/app.js").read_text(encoding="utf-8")
    stylesheet = Path("app/static/style.css").read_text(encoding="utf-8")

    assert "function renderTableValue" in script
    assert "function isTableValue" in script
    assert ".table-view" in stylesheet
    # NUL marks a C++ char cell nothing has written yet; it is drawn blank.
    assert r'value === "\0"' in script


def test_variables_keep_first_seen_order_and_input_values_sit_above_the_view() -> None:
    template = Path("app/templates/index.html").read_text(encoding="utf-8")
    script = Path("app/static/app.js").read_text(encoding="utf-8")
    stylesheet = Path("app/static/style.css").read_text(encoding="utf-8")

    assert 'id="algorithm-inputs"' in template
    assert template.index('id="algorithm-inputs"') < template.index('id="algorithm-view"')
    assert "function variableOrder" in script
    assert "function renderInputs" in script
    assert "inputNames(step)" in script
    assert ".variable-side" in stylesheet



def test_help_page_and_hover_terms() -> None:
    from fastapi.testclient import TestClient

    from app.main import app

    client = TestClient(app)
    page = client.get("/help")
    assert page.status_code == 200 and "使用說明" in page.text and "terms.js" in page.text
    assert 'href="/help"' in client.get("/").text
    terms = Path("app/static/terms.js").read_text(encoding="utf-8")
    script = Path("app/static/app.js").read_text(encoding="utf-8")
    # Every legend label the views draw has an explanation.
    for label in ("Visited", "Frontier", "Current", "Reading", "Changed", "New", "Blocked", "Edge being checked", "Returned"):
        assert f'term: "{label}"' in terms
    assert "item.dataset.term = term || label" in script and "DebuggerTerms" in script


def test_graph_direction_switch_pending_views_and_nested_references() -> None:
    script = Path("app/static/app.js").read_text(encoding="utf-8")
    terms = Path("app/static/terms.js").read_text(encoding="utf-8")
    # A symmetric directed graph can be redrawn directed; only one parallel edge is checked.
    assert "function graphDirectionPicker" in script and "view.undirected.map" in script
    assert "checkedDrawn" in script
    # Views past the precomputed ones are listed and fetched by running again.
    assert "async function loadView" in script and "views: [...state.extraViews, viewId]" in script
    # `row = matrix[1]` names its path; objects list fields by name.
    assert "function objectPath" in script and "function isObjectFields" in script
    # Hovering `row ↪ matrix[1]` outlines that row where matrix is drawn.
    assert "function aliasTargets" in script and ".is-alias-target" in Path("app/static/style.css").read_text(encoding="utf-8")
    assert 'term: "Edge direction"' in terms
    assert "\x00" not in script


def test_chooser_slots_are_plain_questions_with_an_opt_out() -> None:
    script = Path("app/static/app.js").read_text(encoding="utf-8")
    template = Path("app/templates/index.html").read_text(encoding="utf-8")
    assert "程式裡的變數（已幫你選好，不對再改）：" in template
    for question in ("迷宮或圖存在哪？", "queue 是哪個？", "哪個記錄走過了？", "哪個記錄距離？", "串列從哪個開始（head）？"):
        assert question in script
    assert 'new Option("不用", "")' in script and '"可不選"' in script
    # Optional slots are pre-filled only from the backend's likely names.
    assert "state.likely[slot]" in script
    # An optional slot nothing in the code fits is not shown (Dijkstra has no plain queue).
    assert "if (optional && !fitting.length) {" in script
    # The current-vertex row follows the graph pick and is left out for a character map.
    assert "現在走到哪個點？" in script and "這個點會塗黃" in script
    assert "state.maps = payload.maps || []" in script
    assert 'slot === "current" && (state.maps || []).includes(state.choice.variables.graph)' in script


def test_code_in_the_other_language_switches_the_language_with_an_undo() -> None:
    script = Path("app/static/app.js").read_text(encoding="utf-8")
    template = Path("app/templates/index.html").read_text(encoding="utf-8")
    assert 'id="language-note"' in template and 'id="language-undo-button"' in template
    for name in ("function detectLanguage", "function matchLanguageToCode", "function undoLanguageSwitch", "function setLanguage"):
        assert name in script
    assert "已幫你把語言切過去" in script and "改回 ${LANGUAGE_NAMES" in script


def test_views_keep_one_size_per_run_and_zoom_with_buttons() -> None:
    script = Path("app/static/app.js").read_text(encoding="utf-8")
    template = Path("app/templates/index.html").read_text(encoding="utf-8")
    style = Path("app/static/style.css").read_text(encoding="utf-8")
    assert 'id="view-zoom-in"' in template and 'id="view-zoom-out"' in template
    assert "function setupViewZoom" in script and "function runCompanion" in script
    assert "state.viewAreas.get(key)" in script
    assert "zoom: var(--view-zoom, 1)" in style


def test_the_queue_beside_the_drawing_can_be_moved_above_it() -> None:
    # The user's choice (mockup queue-side-mock.png, 2026-11-23): left by default, 上下 | 左右 switches, not saved.
    template = Path("app/templates/index.html").read_text(encoding="utf-8")
    script = Path("app/static/app.js").read_text(encoding="utf-8")
    style = Path("app/static/style.css").read_text(encoding="utf-8")

    assert 'id="companion-layout"' in template and 'data-layout="side" aria-pressed="true"' in template
    assert 'companionLayout: "side"' in script and "function queueColumn" in script
    assert ".algorithm-canvas.has-side-companion" in style
    setup = script[script.index("function setupCompanionLayout"):script.index("function viewKey")]
    assert "localStorage" not in setup and "savePreference" not in setup
