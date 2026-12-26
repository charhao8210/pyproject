"use strict";

const CPP_SAMPLE = `#include <iostream>
using namespace std;

int main() {
    int n;
    cin >> n;
    int a[20] = {};

    for (int i = 0; i < n; ++i) cin >> a[i];

    for (int i = 0; i < n; ++i) {
        for (int j = 0; j + 1 < n - i; ++j) {
            if (a[j] > a[j + 1]) {
                int temp = a[j];
                a[j] = a[j + 1];
                a[j + 1] = temp;
            }
        }
    }

    for (int i = 0; i < n; ++i) cout << a[i] << (i + 1 == n ? '\\n' : ' ');
    return 0;
}`;

const CPP_SAMPLE_STDIN = `6
5 1 4 2 8 3`;

const state = {
    result: null,
    currentStep: 0,
    language: "python",
    drafts: {
        python: null,
        cpp: CPP_SAMPLE,
    },
    stdinDrafts: {
        python: null,
        cpp: CPP_SAMPLE_STDIN,
    },
    objectLabels: new Map(),
    objectTypes: new Map(),
    algorithmGraphPositions: new Map(),
    // Edge direction for graph views: "auto" (the trace's guess), "directed" or "undirected".
    graphDirection: "auto",
    // The run the trace came from, and views asked for beyond the precomputed ones.
    lastRun: null,
    extraViews: [],
    loadingView: null,
    recursionPositions: new Map(),
    // Each view keeps the drawing area it was first fitted to for the whole Run, so a queue or
    // legend appearing does not resize it (the user's choice, mockup zoom-mock.png, 2026-11-23).
    viewAreas: new Map(),
    viewCompanions: new Map(),
    viewZoom: 1,
    // BFS/DFS: the queue or stack left of the drawing ("side") or above it ("top"); not saved
    // (the user's choice, mockup queue-side-mock.png, 2026-11-23).
    companionLayout: "side",
    callChainPositions: new Map(),
    playback: {
        timer: null,
        speed: 1,
    },
    // The algorithm picked in the chooser, `{algorithm, variables: {slot: name}}`, per language;
    // `choice` is the current language's. Nothing is picked until the user clicks a card.
    choice: null,
    choices: {python: null, cpp: null},
    // Slot → candidate variable names for the code in the editor (`/api/candidates`), and
    // the ones with a real sign they fill it (`likely`), which pre-fill optional slots.
    candidates: {},
    computedFirst: [],
    likely: {},
    candidatesTimer: null,
    // Language auto-switch: the code before a paste, the debounce timer, the last switch (for
    // 改回) and whether 改回 was pressed for this code (no switching again until a new paste).
    beforePaste: null,
    languageTimer: null,
    languageSwitch: null,
    languageLock: false,
    running: false,
    sound: false,
    // The side column lists only `pinned` names (checked in 變數 ▾, kept on every step); `all` turns
    // the filter off. Reset by each run.
    variableFilter: {all: false, pinned: new Set()},
    // The view the user picked; it is kept across runs and applied whenever the new trace offers it.
    view: {
        renderer: "auto",
        variable: null,
    },
};

const RENDERER_LABELS = {
    grid: "Grid",
    array: "Bars",
    merge: "Merge",
    cells: "Cells",
    graph: "Graph",
    stack: "Stack",
    queue: "Queue",
    linked_list: "Linked list",
    recursion_tree: "Recursion tree",
    call_tree: "Call chain",
    execution: "Current line",
};

// The algorithm chooser shown before Run (mockup approved 2026-11-11): the user says what the
// program does instead of the page guessing. The backend lists each slot's candidate variables
// (`/api/candidates`) and draws the choice (`DebugRequest.choice`); this only shows them.
const CHOICE_ICONS = {
    bars: '<path d="M5 19v-6M9 19v-9M13 19v-4M17 19v-11"/>',
    sorted: '<path d="M5 19v-3M9 19v-6M13 19v-9M17 19v-12"/>',
    stack: '<rect x="6" y="3.5" width="12" height="4.5" rx="1.5"/><rect x="6" y="9.75" width="12" height="4.5" rx="1.5"/><rect x="6" y="16" width="12" height="4.5" rx="1.5"/>',
    queue: '<rect x="2.5" y="9" width="5.5" height="6" rx="1"/><rect x="9.25" y="9" width="5.5" height="6" rx="1"/><rect x="16" y="9" width="5.5" height="6" rx="1"/>',
    list: '<rect x="2" y="9" width="6" height="6" rx="1"/><path d="M8 12h3"/><rect x="11" y="9" width="6" height="6" rx="1"/><path d="M17 12h3"/><circle cx="21" cy="12" r="1"/>',
    bfs: '<circle cx="12" cy="5" r="2"/><circle cx="6" cy="18" r="2"/><circle cx="18" cy="18" r="2"/><path d="M11 6.8 7 16.2M13 6.8l4 9.4"/>',
    dfs: '<circle cx="17" cy="5" r="2"/><circle cx="12" cy="12" r="2"/><circle cx="7" cy="19" r="2"/><path d="m15.6 6.4-2.2 4.2M10.6 13.4l-2.2 4.2"/>',
    tree: '<circle cx="12" cy="4.5" r="2"/><circle cx="7" cy="12" r="2"/><circle cx="17" cy="12" r="2"/><circle cx="4" cy="19.5" r="2"/><circle cx="10" cy="19.5" r="2"/><path d="m10.9 6.2-2.8 4.1M13.1 6.2l2.8 4.1M6 13.7l-1.1 4M8 13.7l1.1 4"/>',
    other: '<path d="M9.5 9a2.5 2.5 0 1 1 3.5 2.3c-.6.3-1 .9-1 1.6V14"/><circle cx="12" cy="18" r=".6"/>',
};
const ALGORITHM_CHOICES = [
    {group: "陣列", items: [
        {id: "array", label: "Array simulation", hint: "陣列逐格變化", icon: "bars"},
        {id: "sorting", label: "Sorting", hint: "比較與交換", icon: "sorted"},
    ]},
    {group: "資料結構", items: [
        {id: "stack", label: "Stack", hint: "push / pop，top 在上", icon: "stack"},
        {id: "queue", label: "Queue", hint: "front 出、back 進", icon: "queue"},
        {id: "linked_list", label: "Linked List", hint: "節點與 next 箭頭", icon: "list"},
    ]},
    {group: "圖", items: [
        {id: "bfs", label: "BFS", hint: "圖或迷宮 + 左邊 queue", icon: "bfs"},
        {id: "dfs", label: "DFS", hint: "遞迴或 stack 走訪", icon: "dfs"},
    ]},
    {group: "其他", items: [
        {id: "recursion", label: "Recursion", hint: "遞迴樹", icon: "tree"},
        {id: "other", label: "Other", hint: "讓程式自己猜，", warning: "可能畫得不好", icon: "other"},
    ]},
];
// Each choice's slots in order: [slot, the word printed after its select].
// Each slot is asked as a plain question, with what it draws beside it (approved mockup
// chooser-slots-2.png, 2026-11-17). Optional slots offer 「不用」 and are pre-filled only from
// a likely candidate; required ones take the best candidate. Order matters: a variable taken
// by an earlier slot is not pre-filled again.
const CHOICE_SLOTS = {
    array: [{slot: "array", question: "要看哪個陣列？", hint: "畫成長條或一格一格"}],
    sorting: [{slot: "array", question: "要看哪個陣列？", hint: "畫成長條，看比較和交換"}],
    stack: [{slot: "stack", question: "stack 是哪個？", hint: "畫成直立的一疊，top 在上面"}],
    queue: [{slot: "queue", question: "queue 是哪個？", hint: "畫成一排，左邊出、右邊進"}],
    linked_list: [{slot: "node", question: "串列從哪個開始（head）？", hint: "畫成方塊和箭頭"}],
    bfs: [
        {slot: "graph", question: "迷宮或圖存在哪？", hint: "畫成格子，或點和線"},
        {slot: "current", question: "現在走到哪個點？", hint: "這個點會塗黃", optional: true},
        {slot: "queue", question: "queue 是哪個？", hint: "畫在左邊，排隊中的格子加虛線框"},
        {slot: "visited", question: "哪個記錄走過了？", hint: "走過的格子打 ✓", optional: true},
        {slot: "distance", question: "哪個記錄距離？", hint: "距離寫在格子上或點旁邊", optional: true},
    ],
    dfs: [
        {slot: "graph", question: "迷宮或圖存在哪？", hint: "畫成格子，或點和線"},
        {slot: "current", question: "現在走到哪個點？", hint: "這個點會塗黃", optional: true},
        {slot: "stack", question: "stack 是哪個？", hint: "用遞迴寫就選「不用」", optional: true},
        {slot: "visited", question: "哪個記錄走過了？", hint: "走過的格子打 ✓", optional: true},
    ],
    recursion: [],
    other: [],
};
const LANGUAGE_NAMES = {python: "Python", cpp: "C++"};
const CHOICE_LABELS = Object.fromEntries(ALGORITHM_CHOICES.flatMap((group) => group.items).map((item) => [item.id, item.label]));

const STORAGE_PREFIX = "code-visual-debugger";
// At 1× speed, autoplay advances this many steps per second.
const PLAYBACK_STEPS_PER_SECOND = 2;
const PLAYBACK_SPEEDS = [0.25, 0.5, 1, 1.5, 1.75, 2];
// Matches the resizer track in style.css; the minimums keep both columns usable.
const COLUMN_RESIZER_WIDTH = 14;
const COLUMN_MIN_WIDTH = {left: 300, right: 480};
// Panels in the right column never shrink below these heights while a row resizer is dragged.
const ROW_MIN_HEIGHT = {algorithm: 140, stdout: 70};

const elements = {
    runButton: document.querySelector("#run-button"),
    editButton: document.querySelector("#edit-button"),
    languageSelect: document.querySelector("#language-select"),
    languageNote: document.querySelector("#language-note"),
    languageNoteText: document.querySelector("#language-note-text"),
    languageUndoButton: document.querySelector("#language-undo-button"),
    languageNoteClose: document.querySelector("#language-note-close"),
    editorWrap: document.querySelector("#editor-wrap"),
    editor: document.querySelector("#code-editor"),
    editorHighlight: document.querySelector("#editor-highlight"),
    editorGutter: document.querySelector("#editor-gutter"),
    columnResizer: document.querySelector("#column-resizer"),
    rowResizers: [...document.querySelectorAll(".row-resizer")],
    stdinEditor: document.querySelector("#stdin-editor"),
    stdinCount: document.querySelector("#stdin-count"),
    sourceViewer: document.querySelector("#source-viewer"),
    variables: document.querySelector("#variables"),
    stdout: document.querySelector("#stdout"),
    workspace: document.querySelector("#workspace"),
    leftColumn: document.querySelector("#left-column"),
    rightColumn: document.querySelector("#right-column"),
    algorithmPanel: document.querySelector(".algorithm-panel"),
    collapsiblePanels: [...document.querySelectorAll("[data-panel]")],
    themeButton: document.querySelector("#theme-button"),
    soundButton: document.querySelector("#sound-button"),
    playButton: document.querySelector("#play-button"),
    speedSelect: document.querySelector("#speed-select"),
    location: document.querySelector("#current-location"),
    status: document.querySelector("#run-status"),
    message: document.querySelector("#message"),
    slider: document.querySelector("#step-slider"),
    stepLabel: document.querySelector("#step-label"),
    eventLabel: document.querySelector("#event-label"),
    algorithmName: document.querySelector("#algorithm-name"),
    algorithmConfidence: document.querySelector("#algorithm-confidence"),
    algorithmEvidence: document.querySelector("#algorithm-evidence"),
    algorithmView: document.querySelector("#algorithm-view"),
    algorithmInputs: document.querySelector("#algorithm-inputs"),
    viewSelect: document.querySelector("#view-select"),
    viewVariableSelect: document.querySelector("#view-variable-select"),
    loopStartButton: document.querySelector("#loop-start-button"),
    previousButton: document.querySelector("#previous-button"),
    nextButton: document.querySelector("#next-button"),
    loopEndButton: document.querySelector("#loop-end-button"),
    chooser: document.querySelector("#algorithm-chooser"),
    chooserGroups: document.querySelector("#chooser-groups"),
    chooserVariables: document.querySelector("#chooser-variables"),
    chooserSlots: document.querySelector("#chooser-slots"),
    chooserRunButton: document.querySelector("#chooser-run-button"),
    variableFilterButton: document.querySelector("#variable-filter-button"),
    companionLayout: document.querySelector("#companion-layout"),
    variableFilter: document.querySelector("#variable-filter"),
};

const containerTypes = new Set(["list", "tuple", "dict", "set", "frozenset", "object"]);
const SVG_NS = "http://www.w3.org/2000/svg";

elements.runButton.addEventListener("click", runCode);
elements.chooserRunButton.addEventListener("click", runCode);
elements.editButton.addEventListener("click", showEditor);
elements.languageSelect.addEventListener("change", changeLanguage);
elements.languageUndoButton.addEventListener("click", undoLanguageSwitch);
elements.languageNoteClose.addEventListener("click", () => { elements.languageNote.hidden = true; });
elements.themeButton.addEventListener("click", () => setTheme(currentTheme() === "dark" ? "light" : "dark"));
elements.soundButton.addEventListener("click", () => setSound(!state.sound));
[elements.runButton, elements.chooserRunButton, elements.playButton].forEach((button) => {
    button.addEventListener("click", window.DebuggerEffects.burst);
});
elements.viewSelect.addEventListener("change", (event) => chooseView(event.target.value, null));
elements.viewVariableSelect.addEventListener("change", (event) => chooseView(state.view.renderer, event.target.value));
elements.playButton.addEventListener("click", togglePlayback);
elements.speedSelect.addEventListener("change", (event) => setPlaybackSpeed(Number(event.target.value)));
// Skip the innermost loop around the current line (`step.loop` comes from the backend).
elements.loopStartButton.addEventListener("click", () => jumpOutOfLoop("before"));
elements.previousButton.addEventListener("click", () => stepManually(state.currentStep - 1));
elements.nextButton.addEventListener("click", () => stepManually(state.currentStep + 1));
elements.loopEndButton.addEventListener("click", () => jumpOutOfLoop("after"));
elements.slider.addEventListener("input", (event) => stepManually(Number(event.target.value)));
elements.variableFilterButton.addEventListener("click", () => setVariableFilterOpen(elements.variableFilter.hidden));
elements.variableFilter.addEventListener("change", changeVariableFilter);
elements.variableFilter.addEventListener("click", (event) => {
    const button = event.target.closest("[data-check-group]");
    if (!button) return;
    const names = [...elements.variableFilter.querySelectorAll(`input[data-group="${button.dataset.checkGroup}"]`)]
        .map((input) => input.value);
    const check = button.dataset.check === "true";
    names.forEach((name) => (check ? state.variableFilter.pinned.add(name) : state.variableFilter.pinned.delete(name)));
    renderVariableFilter();
    refreshVariables();
});
// The picker closes on a click elsewhere or Escape.
document.addEventListener("pointerdown", (event) => {
    if (!elements.variableFilter.hidden && !event.target.closest("#variable-filter, #variable-filter-button")) {
        setVariableFilterOpen(false);
    }
});
document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && !elements.variableFilter.hidden) setVariableFilterOpen(false);
});
elements.stdinEditor.addEventListener("input", () => {
    updateStdinCount();
    saveDrafts();
});

elements.editor.addEventListener("keydown", (event) => {
    if (event.key !== "Tab") return;
    event.preventDefault();
    const start = elements.editor.selectionStart;
    const end = elements.editor.selectionEnd;
    elements.editor.setRangeText("    ", start, end, "end");
    renderEditorHighlight();
});
// The code before a paste: the draft the language keeps if the paste switches the language.
elements.editor.addEventListener("paste", () => {
    state.beforePaste = elements.editor.value;
    state.languageLock = false;
});
elements.editor.addEventListener("input", () => {
    // Line numbers in an old error no longer match once the code is edited.
    if (state.editorErrors?.length) {
        state.editorErrors = [];
        setMessage("");
    }
    renderEditorHighlight();
    saveDrafts();
    scheduleCandidates();
    clearTimeout(state.languageTimer);
    if (state.beforePaste !== null) {
        const before = state.beforePaste;
        state.beforePaste = null;
        matchLanguageToCode(before);
    } else {
        elements.languageNote.hidden = true;
        state.languageTimer = setTimeout(() => matchLanguageToCode(), 800);
    }
});
// The caret's line number is bold in the gutter, so follow every caret move, not only edits.
document.addEventListener("selectionchange", () => {
    if (document.activeElement === elements.editor) renderEditorGutter();
});
elements.editor.addEventListener("scroll", syncEditorHighlightScroll);
elements.columnResizer.addEventListener("pointerdown", startColumnResize);
elements.columnResizer.addEventListener("pointermove", moveColumnResize);
elements.columnResizer.addEventListener("pointerup", finishColumnResize);
elements.columnResizer.addEventListener("pointercancel", finishColumnResize);
elements.columnResizer.addEventListener("dblclick", () => elements.workspace.style.removeProperty("--left-width"));
elements.columnResizer.addEventListener("keydown", resizeColumnsWithKeyboard);
elements.rowResizers.forEach((resizer) => {
    resizer.addEventListener("pointerdown", startRowResize);
    resizer.addEventListener("pointermove", moveRowResize);
    resizer.addEventListener("pointerup", finishRowResize);
    resizer.addEventListener("pointercancel", finishRowResize);
    resizer.addEventListener("dblclick", resetRowSizes);
    resizer.addEventListener("keydown", resizeRowsWithKeyboard);
});

document.addEventListener("keydown", (event) => {
    if (!state.result || document.activeElement === elements.editor) return;
    if (document.activeElement === elements.stdinEditor && !elements.stdinEditor.readOnly) return;
    if (event.key === "ArrowLeft") {
        event.preventDefault();
        stepManually(state.currentStep - 1);
    } else if (event.key === "ArrowRight") {
        event.preventDefault();
        stepManually(state.currentStep + 1);
    } else if (event.key === " " && !event.target.closest("button, select, input")) {
        event.preventDefault();
        togglePlayback();
    }
});

// Visualizations are sized to their panels, so redraw them when a panel changes size.
let resizeFrame = 0;
const panelResizeObserver = new ResizeObserver(() => {
    cancelAnimationFrame(resizeFrame);
    resizeFrame = requestAnimationFrame(() => {
        const step = state.result?.steps[state.currentStep];
        if (!step) return;
        state.viewAreas.clear();
        renderAlgorithm(currentVisualization(step));
    });
});
panelResizeObserver.observe(elements.algorithmPanel);
// The view also gets shorter inside the panel when the input line above it appears: fit again
// then. Width changes with the variables column on every step, so it does not refit the view.
let algorithmViewHeight = 0;
new ResizeObserver(() => {
    const height = elements.algorithmView.offsetHeight;
    if (height === algorithmViewHeight) return;
    algorithmViewHeight = height;
    state.viewAreas.clear();
    const step = state.result?.steps[state.currentStep];
    if (step) renderAlgorithm(currentVisualization(step));
}).observe(elements.algorithmView);

updateStdinCount();
renderEditorHighlight();
setTheme(currentTheme(), false);
restorePlaybackSpeed();
setSound(readPreference("sound", false) === true, false);
setupPanelToggles();
setupViewZoom();
setupCompanionLayout();
state.drafts.python = elements.editor.value;
state.stdinDrafts.python = elements.stdinEditor.value;
restoreDrafts();
restoreChoices();
renderChooser();
showChooser(true);
refreshCandidates();

// Hovering (or focusing) anything with `data-term` shows what that word means (terms.js).
const hoverTip = document.createElement("div");
hoverTip.className = "hover-tip";
hoverTip.setAttribute("role", "tooltip");
hoverTip.hidden = true;
document.body.append(hoverTip);

function showTermTip(event) {
    const target = event.target.closest?.("[data-term]");
    const tip = target && window.DebuggerTerms?.lookup(target.dataset.term);
    if (!tip) {
        hoverTip.hidden = true;
        return;
    }
    hoverTip.textContent = tip;
    hoverTip.hidden = false;
    const anchorBox = target.getBoundingClientRect();
    const width = hoverTip.offsetWidth;
    const height = hoverTip.offsetHeight;
    const left = Math.min(Math.max(8, anchorBox.left), window.innerWidth - width - 8);
    const below = anchorBox.bottom + 6;
    const top = below + height > window.innerHeight - 8 ? anchorBox.top - height - 6 : below;
    hoverTip.style.left = `${left}px`;
    hoverTip.style.top = `${Math.max(8, top)}px`;
}

document.addEventListener("mouseover", showTermTip);
document.addEventListener("focusin", showTermTip);
document.addEventListener("scroll", () => { hoverTip.hidden = true; }, true);

// The code and stdin of both languages, and the chosen language, survive a page reload.
function saveDrafts() {
    state.drafts[state.language] = elements.editor.value;
    state.stdinDrafts[state.language] = elements.stdinEditor.value;
    writePreference("drafts", {language: state.language, code: state.drafts, stdin: state.stdinDrafts});
}

function restoreDrafts() {
    const saved = readPreference("drafts", null);
    if (!saved || typeof saved !== "object") return;
    ["python", "cpp"].forEach((language) => {
        if (typeof saved.code?.[language] === "string") state.drafts[language] = saved.code[language];
        if (typeof saved.stdin?.[language] === "string") state.stdinDrafts[language] = saved.stdin[language];
    });
    if (saved.language in state.drafts) state.language = saved.language;
    elements.languageSelect.value = state.language;
    elements.editor.value = state.drafts[state.language];
    elements.stdinEditor.value = state.stdinDrafts[state.language];
    updateStdinCount();
    renderEditorHighlight();
}

function changeLanguage(event) {
    elements.languageNote.hidden = true;
    state.languageLock = false;
    setLanguage(event.target.value);
}

// Clear signs of one language; plain snippets (a lone function) say nothing.
function detectLanguage(code) {
    if (/#\s*include\b|\bint\s+main\s*\(|\bc(?:out|in)\s*(?:<<|>>)|\busing\s+namespace\b/.test(code)) return "cpp";
    if (/^\s*(?:def|import|from)\s|\b(?:print|input)\s*\(/m.test(code)) return "python";
    return null;
}

// Code pasted (or typed) under the wrong language moves to the right one, with the code
// (the user's choice, mockup lang-switch.png, 2026-11-17); the note offers the way back.
// `fromDraft` is what the old language keeps: its code before the paste.
function matchLanguageToCode(fromDraft = elements.editor.value) {
    const target = detectLanguage(elements.editor.value);
    if (!target || target === state.language || state.languageLock || state.running) return;
    const code = elements.editor.value;
    state.languageSwitch = {from: state.language, toDraft: state.drafts[target]};
    setLanguage(target, code, fromDraft);
    elements.languageNoteText.textContent = `這段看起來是 ${LANGUAGE_NAMES[target]}，已幫你把語言切過去。`;
    elements.languageUndoButton.textContent = `改回 ${LANGUAGE_NAMES[state.languageSwitch.from]}`;
    elements.languageNote.hidden = false;
    elements.languageSelect.classList.add("is-flash");
    setTimeout(() => elements.languageSelect.classList.remove("is-flash"), 1500);
}

// Back to the old language with the code as it is now; this code is not switched again.
function undoLanguageSwitch() {
    const {from, toDraft} = state.languageSwitch;
    setLanguage(from, elements.editor.value, toDraft);
    state.languageLock = true;
    elements.languageNote.hidden = true;
}

// `code` replaces the next language's draft (it moves with the switch) and `fromDraft` is
// kept as the old language's draft.
function setLanguage(nextLanguage, code = null, fromDraft = elements.editor.value) {
    if (nextLanguage === state.language) return;

    elements.languageSelect.value = nextLanguage;
    state.drafts[state.language] = fromDraft;
    if (code !== null) state.drafts[nextLanguage] = code;
    state.stdinDrafts[state.language] = elements.stdinEditor.value;
    state.choices[state.language] = state.choice;
    state.language = nextLanguage;
    state.choice = state.choices[nextLanguage];
    elements.editor.value = state.drafts[nextLanguage];
    elements.stdinEditor.value = state.stdinDrafts[nextLanguage];
    saveDrafts();
    updateStdinCount();
    renderEditorHighlight();
    resetTraceView();
    state.candidates = {};
    state.computedFirst = [];
    state.candidatesCode = null;
    state.likely = {};
    state.maps = [];
    renderChooser();
    refreshCandidates();
    showEditor();
    elements.editor.focus();
}

function restoreChoices() {
    const saved = readPreference("choices", null);
    ["python", "cpp"].forEach((language) => {
        const choice = saved?.[language];
        if (choice && CHOICE_SLOTS[choice.algorithm] && typeof choice.variables === "object") {
            state.choices[language] = {algorithm: choice.algorithm, variables: {...choice.variables}, picked: {...(choice.picked || {})}};
        }
    });
    state.choice = state.choices[state.language];
}

function saveChoices() {
    state.choices[state.language] = state.choice;
    writePreference("choices", state.choices);
}

// Before Run the chooser fills the right column; Variables and stdout come back after Run.
function showChooser(visible) {
    elements.chooser.hidden = !visible;
    elements.rightColumn.classList.toggle("is-choosing", visible);
    updateRunButtons();
}

function renderChooser() {
    elements.chooserGroups.replaceChildren(...ALGORITHM_CHOICES.map(({group, items}) => {
        const section = document.createElement("div");
        section.className = "chooser-group";
        const heading = textSpan(group, "chooser-group-name");
        const cards = document.createElement("div");
        cards.className = "chooser-cards";
        cards.append(...items.map((item) => {
            const card = document.createElement("button");
            card.type = "button";
            card.className = `chooser-card${item.id === "other" ? " is-other" : ""}`;
            card.setAttribute("aria-pressed", String(state.choice?.algorithm === item.id));
            card.dataset.term = item.label;
            const icon = document.createElementNS(SVG_NS, "svg");
            icon.setAttribute("viewBox", "0 0 24 24");
            icon.setAttribute("aria-hidden", "true");
            icon.classList.add("chooser-icon");
            icon.innerHTML = CHOICE_ICONS[item.icon];
            const text = document.createElement("span");
            text.className = "chooser-text";
            const hint = textSpan(item.hint, "chooser-card-hint");
            if (item.warning) hint.append(textSpan(item.warning, "chooser-warning"));
            text.append(textSpan(item.label, "chooser-card-label"), hint);
            card.append(icon, text);
            card.addEventListener("click", () => pickAlgorithm(item.id));
            return card;
        }));
        section.append(heading, cards);
        return section;
    }));
    renderChooserSlots();
}

function pickAlgorithm(algorithm) {
    state.choice = {algorithm, variables: {...(state.choice?.variables || {})}, picked: {...(state.choice?.picked || {})}};
    renderChooser();
    saveChoices();
}

// One row per slot of the picked algorithm: its question, a select of the backend's
// candidates, and what it draws. A pick (「不用」 included) stays while the code still has it;
// otherwise the slot is pre-filled so that Run usually needs nothing more (the user's aim).
function renderChooserSlots() {
    const slots = state.choice ? CHOICE_SLOTS[state.choice.algorithm] : [];
    elements.chooserVariables.hidden = !slots.length;
    const taken = new Set();
    elements.chooserSlots.replaceChildren(...slots.flatMap(({slot, question, hint, optional}) => {
        const names = (state.choice.algorithm === "array" ? state.computedFirst : state.candidates[slot]) || [];
        // A maze has no vertices to light, so the row is left out (graph is set by the row above).
        if (slot === "current" && (state.maps || []).includes(state.choice.variables.graph)) {
            state.choice.variables[slot] = "";
            return [];
        }
        // Any 1D array fits a queue or stack slot; an optional one is shown only when the code
        // really uses something that way. A priority_queue is not a queue here, and a
        // select offering only 「不用」 (or `vis`) would just puzzle, so the row is left out.
        const fitting = optional && (slot === "queue" || slot === "stack") ? state.likely[slot] || [] : names;
        if (optional && !fitting.length) {
            state.choice.variables[slot] = "";
            return [];
        }
        const options = names.map((name) => new Option(name, name));
        if (optional) options.push(new Option("不用", ""));
        else if (!names.length) options.push(new Option("（這段程式沒有適合的變數）", ""));
        const select = document.createElement("select");
        select.className = "chooser-select";
        select.setAttribute("aria-label", question);
        select.append(...options);
        const variables = state.choice.variables;
        // Only a name the user picked is kept; a pre-fill made before the candidates arrived
        // (「不用」 for want of any) is guessed again.
        const kept = state.choice.picked?.[slot] && options.some((option) => option.value === variables[slot]);
        // `dist = {0: 0}` with `v not in dist` records both the visits and the distances.
        const guess = (optional ? state.likely[slot] || [] : names).find((name) => !taken.has(name) || (slot === "distance" && name === variables.visited));
        select.value = kept ? variables[slot] : guess ?? options[options.length - 1].value;
        variables[slot] = select.value;
        if (select.value) taken.add(select.value);
        select.addEventListener("change", () => {
            variables[slot] = select.value;
            state.choice.picked = {...state.choice.picked, [slot]: true};
            saveChoices();
            if (slot === "graph") renderChooserSlots();
        });
        const label = textSpan(question, "chooser-slot-question");
        if (optional) label.append(textSpan("可不選", "chooser-slot-optional"));
        const row = document.createElement("div");
        row.className = "chooser-slot";
        row.append(label, select, textSpan(hint, "chooser-slot-hint"));
        return [row];
    }));
    updateRunButtons();
}

function updateRunButtons() {
    const label = state.choice ? `Run as ${CHOICE_LABELS[state.choice.algorithm]}` : "Run";
    [elements.runButton, elements.chooserRunButton].forEach((button) => {
        button.querySelector(".run-label").textContent = label;
        button.disabled = state.running || !state.choice;
    });
    elements.runButton.title = state.choice ? "" : "先在右邊選這個程式在做什麼";
    // While Run waits, the algorithm, its variables and the test data stay as sent (the user's choice).
    elements.chooser.querySelectorAll(".chooser-card, .chooser-select").forEach((control) => {
        control.disabled = state.running;
    });
    // After Run the test data stays readable but fixed, like the code, until Edit code.
    elements.stdinEditor.readOnly = state.running || !elements.sourceViewer.classList.contains("hidden");
}

// Candidates follow the code as it is typed, read by the backend a moment after typing stops.
function scheduleCandidates() {
    clearTimeout(state.candidatesTimer);
    state.candidatesTimer = setTimeout(refreshCandidates, 400);
}

// The server's answer. A crash answers with plain text, which `response.json()` turned into
// `Unexpected token 'I', "Internal S"... is not valid JSON`.
async function readAnswer(response) {
    try {
        return await response.json();
    } catch {
        throw new Error(`伺服器發生錯誤（HTTP ${response.status}），這次沒有執行結果。原因會寫在執行伺服器的視窗裡。`);
    }
}

async function refreshCandidates() {
    const code = elements.editor.value;
    const language = state.language;
    try {
        const response = await fetch("/api/candidates", {
            method: "POST",
            headers: {"Content-Type": "application/json"},
            body: JSON.stringify({code, language}),
        });
        if (!response.ok) return;
        const payload = await response.json();
        if (code !== elements.editor.value || language !== state.language) return;
        state.candidates = payload.slots || {};
        state.computedFirst = payload.computed_first || [];
        state.candidatesCode = code;
        state.likely = payload.likely || {};
        state.maps = payload.maps || [];
        renderChooserSlots();
        if (state.choice) saveChoices();
    } catch {
        // The selects keep their last candidates; Run still sends the picked names.
    }
}

function resetTraceView() {
    stopPlayback();
    state.result = null;
    state.currentStep = 0;
    elements.slider.min = "0";
    elements.slider.max = "0";
    elements.slider.value = "0";
    elements.slider.disabled = true;
    updateTimelineButtons();
    elements.location.textContent = "Not running";
    elements.stepLabel.textContent = "No trace";
    elements.eventLabel.textContent = "—";
    elements.variables.replaceChildren();
    elements.variables.hidden = true;
    setVariableFilterOpen(false);
    elements.variableFilterButton.disabled = true;
    elements.stdout.innerHTML = '<span class="output-placeholder">Program output appears here.</span>';
    elements.algorithmName.textContent = "Algorithm";
    elements.algorithmConfidence.textContent = "Not analyzed";
    elements.algorithmEvidence.textContent = "Run code to detect its structure";
    elements.algorithmView.className = "algorithm-canvas empty-state";
    elements.algorithmView.textContent = "Run the program to see its data structure drawn here.";
    elements.algorithmInputs.replaceChildren();
    elements.algorithmInputs.hidden = true;
    configureViewSelects();
    setMessage("");
    setStatus("idle", "Ready");
}

function availableViews() {
    return state.result?.algorithm?.views || [];
}

// The picked view, if this trace offers that renderer; otherwise null, which means automatic.
function effectiveView() {
    if (state.view.renderer === "auto") return null;
    const sameRenderer = availableViews().filter((view) => view.renderer === state.view.renderer);
    return sameRenderer.find((view) => view.variable === state.view.variable) || sameRenderer[0] || null;
}

function currentVisualization(step) {
    const view = effectiveView();
    if (!view) return step.visualization;
    if (view.pending) return {renderer: view.renderer, ready: false, pending: true, name: view.variable};
    return step.views?.[view.id] || {renderer: view.renderer, ready: false};
}

function configureViewSelects() {
    const renderers = [...new Set(availableViews().map((view) => view.renderer))];
    const autoRenderer = state.result?.algorithm?.auto_renderer || state.result?.algorithm?.renderer;
    const choice = state.result?.algorithm?.choice;
    // A picked algorithm names the first entry after itself and its variables: `BFS (g + q)`.
    const autoLabel = choice
        ? `${choice.label}${choice.variables.length ? ` (${choice.variables.join(" + ")})` : ""}`
        : autoRenderer ? `Auto (${RENDERER_LABELS[autoRenderer] || autoRenderer})` : "Auto";
    elements.viewSelect.replaceChildren(
        new Option(autoLabel, "auto"),
        ...renderers.map((renderer) => new Option(RENDERER_LABELS[renderer] || renderer, renderer)),
    );
    elements.viewSelect.disabled = !renderers.length;
    updateViewSelects();
}

function updateViewSelects() {
    const view = effectiveView();
    elements.viewSelect.value = view ? view.renderer : "auto";
    const variables = view?.variable
        ? availableViews().filter((item) => item.renderer === view.renderer).map((item) => item.variable)
        : [];
    // Variables past the precomputed ones are still listed; picking one runs the program again.
    const pending = new Set(availableViews().filter((item) => item.renderer === view?.renderer && item.pending).map((item) => item.variable));
    elements.viewVariableSelect.replaceChildren(
        ...variables.map((name) => new Option(pending.has(name) ? `${name} (runs again)` : name, name)),
    );
    elements.viewVariableSelect.hidden = !variables.length;
    if (view?.variable) elements.viewVariableSelect.value = view.variable;
}

function chooseView(renderer, variable) {
    state.view = {renderer, variable};
    updateViewSelects();
    if (state.result?.steps.length) renderStep();
    const view = effectiveView();
    if (view?.pending) loadView(view.id);
}

// Run the same program again asking for one more view (`DebugRequest.views`), then show it at
// the same step. Only the first few views per kind are computed up front, to keep traces small.
async function loadView(viewId) {
    if (!state.lastRun || state.loadingView) return;
    state.loadingView = viewId;
    const step = state.currentStep;
    try {
        const response = await fetch("/api/debug", {
            method: "POST",
            headers: {"Content-Type": "application/json"},
            body: JSON.stringify({...state.lastRun, views: [...state.extraViews, viewId]}),
        });
        const payload = await readAnswer(response);
        if (!response.ok) throw new Error(apiErrorMessage(payload));
        state.extraViews = [...state.extraViews, viewId];
        state.result = payload;
        state.currentStep = Math.min(step, Math.max(0, payload.steps.length - 1));
        indexObjects(payload.steps);
        configureViewSelects();
        configureTimeline();
        if (payload.steps.length) renderStep();
    } catch (error) {
        setMessage(error instanceof Error ? error.message : String(error));
    } finally {
        state.loadingView = null;
    }
}

function renderEditorHighlight() {
    const fragment = document.createDocumentFragment();
    SyntaxHighlighter.appendTokens(fragment, SyntaxHighlighter.tokenize(elements.editor.value, state.language));
    // A trailing newline only gets a line box when something follows it, so the colored layer
    // would be one line shorter than the textarea and drift out of alignment when scrolled.
    fragment.append(" ");
    // Error bands sit behind the text and scroll with it, one per rejected line.
    const lineHeight = parseFloat(getComputedStyle(elements.editorHighlight).lineHeight) || 26;
    const paddingTop = parseFloat(getComputedStyle(elements.editorHighlight).paddingTop) || 0;
    (state.editorErrors || []).forEach((issue) => {
        const band = document.createElement("span");
        band.className = "editor-error-line";
        band.style.top = `${paddingTop + (issue.line - 1) * lineHeight}px`;
        band.style.height = `${lineHeight}px`;
        band.title = issue.message;
        fragment.append(band);
    });
    elements.editorHighlight.replaceChildren(fragment);
    renderEditorGutter();
    syncEditorHighlightScroll();
}

function renderEditorGutter() {
    const value = elements.editor.value;
    const lineCount = value.split("\n").length;
    const caretLine = value.slice(0, elements.editor.selectionStart).split("\n").length;
    const errorLines = new Set((state.editorErrors || []).map((issue) => issue.line));
    const numbers = elements.editorGutter.children;
    while (numbers.length > lineCount) numbers[numbers.length - 1].remove();
    while (numbers.length < lineCount) {
        const number = document.createElement("span");
        number.className = "editor-line-number";
        number.textContent = String(numbers.length + 1);
        elements.editorGutter.append(number);
    }
    [...numbers].forEach((number, index) => {
        number.classList.toggle("current", index + 1 === caretLine);
        number.classList.toggle("error", errorLines.has(index + 1));
    });
    elements.editorGutter.scrollTop = elements.editor.scrollTop;
}

function syncEditorHighlightScroll() {
    elements.editorHighlight.scrollTop = elements.editor.scrollTop;
    elements.editorHighlight.scrollLeft = elements.editor.scrollLeft;
    elements.editorGutter.scrollTop = elements.editor.scrollTop;
}

function setLeftColumnWidth(width) {
    const total = elements.workspace.clientWidth;
    const maxWidth = total - COLUMN_RESIZER_WIDTH - COLUMN_MIN_WIDTH.right;
    const clamped = Math.round(Math.min(Math.max(COLUMN_MIN_WIDTH.left, width), maxWidth));
    elements.workspace.style.setProperty("--left-width", `${clamped}px`);
}

function startColumnResize(event) {
    if (event.button !== 0) return;
    elements.columnResizer.setPointerCapture(event.pointerId);
    elements.columnResizer.classList.add("is-dragging");
    document.body.classList.add("is-resizing-columns");
    event.preventDefault();
}

function moveColumnResize(event) {
    if (!elements.columnResizer.hasPointerCapture(event.pointerId)) return;
    const left = elements.workspace.getBoundingClientRect().left;
    setLeftColumnWidth(event.clientX - left - COLUMN_RESIZER_WIDTH / 2);
}

function finishColumnResize(event) {
    if (elements.columnResizer.hasPointerCapture(event.pointerId)) {
        elements.columnResizer.releasePointerCapture(event.pointerId);
    }
    elements.columnResizer.classList.remove("is-dragging");
    document.body.classList.remove("is-resizing-columns");
}

function resizeColumnsWithKeyboard(event) {
    if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
    event.preventDefault();
    // Stop the document-level handler from also moving the trace a step.
    event.stopPropagation();
    const current = elements.leftColumn.getBoundingClientRect().width;
    setLeftColumnWidth(current + (event.key === "ArrowLeft" ? -24 : 24));
}

// A row resizer moves the boundary between the nearest open panels above and below it.
// While resizing, every open panel's height becomes its flex-grow (with a zero basis), so
// the panels keep exactly these heights and scale together when the window changes.
function rowResizeNeighbours(resizer) {
    const panels = [...elements.rightColumn.querySelectorAll(":scope > .panel")];
    const open = (panel) => !panel.classList.contains("is-collapsed");
    const above = panels.filter((panel) => resizer.compareDocumentPosition(panel) & Node.DOCUMENT_POSITION_PRECEDING);
    const below = panels.filter((panel) => resizer.compareDocumentPosition(panel) & Node.DOCUMENT_POSITION_FOLLOWING);
    return {above: above.reverse().find(open), below: below.find(open), panels: panels.filter(open)};
}

function freezeRowSizes(panels) {
    // Measure every panel before writing any size: each write reflows the column.
    const heights = panels.map((panel) => panel.getBoundingClientRect().height);
    panels.forEach((panel, index) => setRowSize(panel, heights[index]));
}

function setRowSize(panel, height) {
    panel.classList.add("has-row-size");
    panel.style.setProperty("--row-grow", String(Math.round(height)));
}

function moveRowBoundary(resizer, delta) {
    const {above, below, panels} = rowResizeNeighbours(resizer);
    if (!above || !below) return;
    freezeRowSizes(panels);
    const aboveHeight = above.getBoundingClientRect().height;
    const total = aboveHeight + below.getBoundingClientRect().height;
    const minimum = (panel) => ROW_MIN_HEIGHT[panel.dataset.panel] || 80;
    const next = Math.min(Math.max(minimum(above), aboveHeight + delta), total - minimum(below));
    setRowSize(above, next);
    setRowSize(below, total - next);
}

function startRowResize(event) {
    if (event.button !== 0) return;
    const resizer = event.currentTarget;
    resizer.setPointerCapture(event.pointerId);
    resizer.classList.add("is-dragging");
    resizer.dataset.lastY = String(event.clientY);
    document.body.classList.add("is-resizing-rows");
    event.preventDefault();
}

function moveRowResize(event) {
    const resizer = event.currentTarget;
    if (!resizer.hasPointerCapture(event.pointerId)) return;
    moveRowBoundary(resizer, event.clientY - Number(resizer.dataset.lastY));
    resizer.dataset.lastY = String(event.clientY);
}

function finishRowResize(event) {
    const resizer = event.currentTarget;
    if (resizer.hasPointerCapture(event.pointerId)) resizer.releasePointerCapture(event.pointerId);
    resizer.classList.remove("is-dragging");
    document.body.classList.remove("is-resizing-rows");
}

function resetRowSizes() {
    elements.rightColumn.querySelectorAll(":scope > .panel").forEach((panel) => {
        panel.classList.remove("has-row-size");
        panel.style.removeProperty("--row-grow");
    });
}

function resizeRowsWithKeyboard(event) {
    if (event.key !== "ArrowUp" && event.key !== "ArrowDown") return;
    event.preventDefault();
    event.stopPropagation();
    moveRowBoundary(event.currentTarget, event.key === "ArrowUp" ? -24 : 24);
}

// A resizer shows only when it has an open panel directly above it and one somewhere below;
// that keeps one handle per boundary when a panel in the middle is collapsed.
function updateRowResizers() {
    elements.rowResizers.forEach((resizer) => {
        const previous = resizer.previousElementSibling;
        const {below} = rowResizeNeighbours(resizer);
        resizer.hidden = !(previous && !previous.classList.contains("is-collapsed") && below);
    });
}

function readPreference(name, fallback) {
    try {
        const value = localStorage.getItem(`${STORAGE_PREFIX}:${name}`);
        return value === null ? fallback : JSON.parse(value);
    } catch (_error) {
        return fallback;
    }
}

function writePreference(name, value) {
    try {
        localStorage.setItem(`${STORAGE_PREFIX}:${name}`, JSON.stringify(value));
    } catch (_error) {
        // Storage can be unavailable in privacy-restricted browser contexts.
    }
}

function currentTheme() {
    return document.documentElement.dataset.theme === "light" ? "light" : "dark";
}

function setTheme(theme, persist = true) {
    document.documentElement.dataset.theme = theme;
    elements.themeButton.textContent = theme === "dark" ? "Light theme" : "Dark theme";
    // The theme is read before app.js loads, so it is stored as a plain string.
    if (persist) {
        try {
            localStorage.setItem(`${STORAGE_PREFIX}:theme`, theme);
        } catch (_error) {
            // Storage can be unavailable in privacy-restricted browser contexts.
        }
    }
}

function setupPanelToggles() {
    const saved = readPreference("panels", {});
    elements.collapsiblePanels.forEach((panel) => {
        panel.querySelector(".panel-toggle").addEventListener("click", () => {
            setPanelExpanded(panel, panel.classList.contains("is-collapsed"));
            // Input values move to Variables while the algorithm panel is hidden.
            if (state.result?.steps.length) renderStep();
            writePreference("panels", Object.fromEntries(elements.collapsiblePanels.map((item) => [
                item.dataset.panel,
                !item.classList.contains("is-collapsed"),
            ])));
        });
        setPanelExpanded(panel, saved?.[panel.dataset.panel] !== false);
    });
}

function setPanelExpanded(panel, expanded) {
    const button = panel.querySelector(".panel-toggle");
    document.getElementById(button.getAttribute("aria-controls")).hidden = !expanded;
    panel.classList.toggle("is-collapsed", !expanded);
    button.textContent = expanded ? "Hide" : "Show";
    button.setAttribute("aria-expanded", String(expanded));

    const columnCollapsed = (column) => [...column.querySelectorAll("[data-panel]")]
        .every((item) => item.classList.contains("is-collapsed"));
    elements.workspace.classList.toggle("left-collapsed", columnCollapsed(elements.leftColumn));
    elements.workspace.classList.toggle("right-collapsed", columnCollapsed(elements.rightColumn));
    updateRowResizers();
}

// Sounds are off until the user turns them on.
function setSound(on, persist = true) {
    state.sound = on;
    elements.soundButton.textContent = on ? "音效：開" : "音效：關";
    elements.soundButton.setAttribute("aria-pressed", String(on));
    if (persist) writePreference("sound", on);
}

function restorePlaybackSpeed() {
    const speed = Number(readPreference("speed", 1));
    setPlaybackSpeed(PLAYBACK_SPEEDS.includes(speed) ? speed : 1, false);
}

function setPlaybackSpeed(speed, persist = true) {
    state.playback.speed = speed;
    elements.speedSelect.value = String(speed);
    if (persist) writePreference("speed", speed);
}

function togglePlayback() {
    if (state.playback.timer) stopPlayback();
    else startPlayback();
}

function startPlayback() {
    if (!state.result?.steps.length) return;
    if (state.currentStep >= state.result.steps.length - 1) goToStep(0);
    scheduleNextPlaybackStep();
    updatePlayButton();
}

function scheduleNextPlaybackStep() {
    // Each tick reads the current speed, so changing it mid-playback applies on the next step.
    const delay = 1000 / (PLAYBACK_STEPS_PER_SECOND * state.playback.speed);
    state.playback.timer = window.setTimeout(() => {
        goToStep(state.currentStep + 1);
        if (state.currentStep >= state.result.steps.length - 1) stopPlayback();
        else scheduleNextPlaybackStep();
    }, delay);
}

function stopPlayback() {
    window.clearTimeout(state.playback.timer);
    state.playback.timer = null;
    updatePlayButton();
}

function updatePlayButton() {
    const playing = Boolean(state.playback.timer);
    elements.playButton.setAttribute("aria-pressed", String(playing));
    elements.playButton.querySelector(".play-icon").textContent = playing ? "❚❚" : "▶";
    elements.playButton.querySelector(".play-label").textContent = playing ? "Pause" : "Play";
}

function stepManually(index) {
    stopPlayback();
    goToStep(index);
}

async function runCode() {
    if (!state.choice || state.running) return;
    const code = elements.editor.value;
    const stdin = elements.stdinEditor.value;
    stopPlayback();
    setMessage("");
    setEditorErrors([]);
    setStatus("running", "Running");
    state.running = true;
    updateRunButtons();
    elements.languageSelect.disabled = true;

    try {
        // Run pressed right after the code changed: the variables to draw may still be on their way.
        if (state.candidatesCode !== code) await refreshCandidates();
        const run = {code, stdin, language: state.language, choice: state.choice};
        const response = await fetch("/api/debug", {
            method: "POST",
            headers: {"Content-Type": "application/json"},
            body: JSON.stringify(run),
        });
        state.lastRun = run;
        state.extraViews = [];
        const payload = await readAnswer(response);
        if (!response.ok) {
            // Syntax and compile errors cannot run, so point at the rejected lines in the editor.
            // The previous run's trace no longer matches this code, so clear it.
            resetTraceView();
            if (payload?.detail?.issues?.length) {
                showEditor();
                setEditorErrors(payload.detail.issues);
            }
            throw new Error(apiErrorMessage(payload));
        }

        state.result = payload;
        state.floatEggShown = false;
        // RE and TLE buzz like a compile error (the user's choice).
        if (state.sound) window.DebuggerEffects.compileSound(payload.status === "completed");
        // Checks are not kept between runs (the user's choice).
        state.variableFilter = {all: false, pinned: new Set()};
        setVariableFilterOpen(false);
        elements.variableFilterButton.disabled = false;
        state.currentStep = payload.status === "completed" ? 0 : Math.max(0, payload.steps.length - 1);
        state.algorithmGraphPositions.clear();
        state.recursionPositions.clear();
        state.callChainPositions.clear();
        state.viewAreas.clear();
        state.viewCompanions.clear();
        indexObjects(payload.steps);
        renderAlgorithmProfile(payload.algorithm);
        configureViewSelects();
        showViewer();
        configureTimeline();

        if (payload.steps.length > 0) {
            renderStep();
        } else {
            renderEmptyTrace();
        }

        if (payload.status === "completed") {
            const total = payload.total_steps ? ` / ${payload.total_steps}${payload.more_steps ? "+" : ""}` : "";
            setStatus("success", `${payload.steps.length}${total} steps`);
        } else if (payload.status === "exception") {
            setStatus("error", payload.error?.type || "Exception");
        } else if (payload.status === "timeout") {
            setStatus("error", "TLE · time limit");
        } else {
            setStatus("error", "Too many steps");
        }
    } catch (error) {
        setStatus("error", "Cannot run");
        if (state.sound) window.DebuggerEffects.compileSound(false);
        setMessage(error instanceof Error ? error.message : String(error));
    } finally {
        state.running = false;
        updateRunButtons();
        elements.languageSelect.disabled = false;
    }
}

function updateStdinCount() {
    const length = elements.stdinEditor.value.length;
    elements.stdinCount.textContent = `${length} char${length === 1 ? "" : "s"}`;
}

function apiErrorMessage(payload) {
    const detail = payload?.detail;
    if (typeof detail === "string") return detail;
    if (detail?.issues?.length) {
        const lines = detail.issues.map((issue) => {
            const location = issue.line ? `Line ${issue.line}: ` : "";
            return `${location}${issue.message}`;
        });
        return [detail.message, ...lines].filter(Boolean).join("\n");
    }
    if (Array.isArray(detail)) {
        return detail.map((item) => item.msg).join("\n");
    }
    return "The debugger could not run this program.";
}

function setStatus(kind, text) {
    elements.status.className = `status-pill ${kind}`;
    elements.status.innerHTML = '<span class="status-dot"></span>';
    elements.status.append(document.createTextNode(text));
}

function setMessage(text, kind = "error") {
    elements.message.textContent = text;
    elements.message.classList.toggle("hidden", !text);
    elements.message.classList.toggle("is-tle", kind === "tle");
    elements.message.classList.toggle("is-note", kind === "note");
}

// C++ loop lines stop being traced after `loop_stop_limit` stops, so a long loop still
// finishes; every step after that says which lines ran on unseen.
function cappedNote(step) {
    const lines = (state.result?.capped || []).filter((entry) => entry.step < step.step).map((entry) => entry.line);
    if (!lines.length) return "";
    const unique = [...new Set(lines)].sort((a, b) => a - b);
    const limit = state.result.loop_stop_limit;
    return `Line${unique.length > 1 ? "s" : ""} ${unique.join(", ")} stopped being shown after ${limit} runs each; `
        + "the program kept running them without stopping, so the steps after that skip ahead.";
}

// Lines the compiler or syntax check rejected; drawn in the editor until the code changes.
function setEditorErrors(issues) {
    state.editorErrors = (issues || []).filter((issue) => Number.isInteger(issue.line));
    renderEditorHighlight();
}

function showViewer() {
    elements.editorWrap.classList.add("hidden");
    elements.sourceViewer.classList.remove("hidden");
    elements.editButton.classList.remove("hidden");
    showChooser(false);
}

function showEditor() {
    stopPlayback();
    elements.sourceViewer.classList.add("hidden");
    elements.editorWrap.classList.remove("hidden");
    elements.editButton.classList.add("hidden");
    elements.stdinEditor.readOnly = state.running;
    // Editing goes back to the chooser, so the algorithm can be changed before the next Run.
    showChooser(true);
    elements.editor.focus();
}

function configureTimeline() {
    const lastIndex = Math.max(0, state.result.steps.length - 1);
    elements.slider.max = String(lastIndex);
    elements.slider.value = String(state.currentStep);
    elements.slider.disabled = state.result.steps.length === 0;
    updateTimelineButtons();
}

function goToStep(index) {
    if (!state.result?.steps.length) return;
    const pageScrollX = window.scrollX;
    const pageScrollY = window.scrollY;
    state.currentStep = Math.max(0, Math.min(index, state.result.steps.length - 1));
    renderStep();
    requestAnimationFrame(() => window.scrollTo(pageScrollX, pageScrollY));
    // Reaching the last step plays how the program ended; other steps are silent (the user's choice).
    if (state.sound && state.currentStep === state.result.steps.length - 1) {
        window.DebuggerEffects.resultSound(state.result.status);
    }
    // Easter egg, once per Run, from the step whose line prints 0.1 + 0.2's float (the user's choice).
    const printed = state.result.steps.findIndex((step) => step.stdout?.includes("0.30000000000000004"));
    if (!state.floatEggShown && printed >= 0 && state.currentStep >= printed) {
        state.floatEggShown = true;
        window.DebuggerEffects.floatCrash();
    }
}

function renderStep() {
    const step = state.result.steps[state.currentStep];
    const visualization = currentVisualization(step);
    renderSource(step.line, lineProblem(step));
    renderVariables(step, visualization);
    renderInputs(step, visualization);
    renderOutput(step.stdout);
    renderRuntimeMessage(step);
    renderAlgorithm(visualization);

    elements.location.textContent = `Line ${step.line}`;
    elements.stepLabel.textContent = `Step ${state.currentStep + 1} / ${state.result.steps.length}`;
    elements.eventLabel.textContent = step.event;
    elements.eventLabel.dataset.term = step.event;
    elements.slider.value = String(state.currentStep);
    updateTimelineButtons();
}

function updateTimelineButtons() {
    const hasSteps = Boolean(state.result?.steps.length);
    const atStart = state.currentStep === 0;
    const atEnd = !hasSteps || state.currentStep === state.result.steps.length - 1;
    const loop = hasSteps ? state.result.steps[state.currentStep]?.loop : null;
    // Outside every loop both loop buttons are unavailable.
    elements.loopStartButton.disabled = loop?.before == null;
    elements.previousButton.disabled = !hasSteps || atStart;
    elements.nextButton.disabled = !hasSteps || atEnd;
    elements.loopEndButton.disabled = loop?.after == null || loop.after === state.currentStep;
    elements.playButton.disabled = !hasSteps;
}

function jumpOutOfLoop(direction) {
    const target = state.result?.steps[state.currentStep]?.loop?.[direction];
    if (target != null) stepManually(target);
}

// "error" for a runtime error (RE), "timeout" where a TLE or the step limit stopped the run.
function lineProblem(step) {
    if (step.event === "exception") return "error";
    if (step.event === "stopped") return "timeout";
    return null;
}

function renderSource(currentLine, problem = null) {
    const lines = state.result.source.split("\n");
    const lineTokens = SyntaxHighlighter.lines(state.result.source, state.result.language);
    elements.sourceViewer.replaceChildren();
    lines.forEach((code, index) => {
        const line = document.createElement("div");
        line.className = "source-line";
        if (index + 1 === currentLine) line.classList.add("current");
        if (index + 1 === currentLine && problem) line.classList.add(problem);

        const number = document.createElement("span");
        number.className = "line-number";
        number.textContent = String(index + 1);
        const content = document.createElement("span");
        content.className = "line-code";
        // Indentation stays outside `.line-text` so the current-line mark covers only the code.
        const indent = code.match(/^\s*/)[0];
        const text = document.createElement("span");
        text.className = "line-text";
        const tokens = SyntaxHighlighter.skipCharacters(lineTokens[index] || [], indent.length);
        if (tokens.length) SyntaxHighlighter.appendTokens(text, tokens);
        else text.textContent = " ";
        content.append(indent, text);
        line.append(number, content);
        elements.sourceViewer.append(line);
    });

    requestAnimationFrame(() => scrollCurrentSourceLine());
}

function scrollCurrentSourceLine() {
    const currentLine = elements.sourceViewer.querySelector(".source-line.current");
    if (!currentLine) return;

    const viewerRect = elements.sourceViewer.getBoundingClientRect();
    const lineRect = currentLine.getBoundingClientRect();
    const lineTop = elements.sourceViewer.scrollTop + lineRect.top - viewerRect.top;
    const lineBottom = lineTop + lineRect.height;
    const visibleTop = elements.sourceViewer.scrollTop + 32;
    const visibleBottom = elements.sourceViewer.scrollTop + elements.sourceViewer.clientHeight - 32;

    if (lineTop >= visibleTop && lineBottom <= visibleBottom) return;
    const target = lineTop - elements.sourceViewer.clientHeight / 2 + lineRect.height / 2;
    elements.sourceViewer.scrollTo({top: Math.max(0, target), behavior: "smooth"});
}

// Values read from stdin and never changed (`n`, `m`) are shown once beside the visualization,
// so Variables hides them, also before they are read (C++ would show garbage there).
function inputNames(step) {
    if (elements.algorithmPanel.classList.contains("is-collapsed")) return [];
    return (step.inputs || []).map((entry) => entry.name);
}

function renderInputs(step, visualization) {
    const drawn = new Set((visualization?.uses || []).map(String));
    // On the line that reads a value (`cin >> n`) it already shows, blue, with the value it gets.
    const appearing = step.usage?.appearing || {};
    const shown = (step.inputs || [])
        .filter((entry) => !drawn.has(entry.name) && (entry.read || Object.hasOwn(appearing, entry.name)))
        .map((entry) => (entry.read ? [entry, false] : [{name: entry.name, ...appearing[entry.name].value}, true]));
    const onLine = new Set(step.usage?.line || []);
    elements.algorithmInputs.replaceChildren(...shown.map(([entry, isNew]) => {
        const item = textSpan(`${entry.name} = ${numberText(entry)}`, "algorithm-readout");
        item.classList.toggle("is-on-line", onLine.has(entry.name));
        item.classList.toggle("is-new", isNew);
        return item;
    }));
    elements.algorithmInputs.hidden = !shown.length;
}

// The variables checked in 變數 ▾, drawn beside the view as they are after the highlighted line
// has run (the moment the view draws), with no marks: single values share one card, a
// container shows its values in cells (the user's design, 2026-11-17).
function renderVariables(step, visualization) {
    const hidden = new Set([...(visualization?.uses || []).map(String), ...inputNames(step)]);
    // Variables the highlighted line creates are listed already, with the value they get.
    const locals = {...(step.locals || {})};
    const globals = {...(step.globals || {})};
    Object.entries(step.usage?.appearing || {}).forEach(([name, entry]) => {
        (entry.global ? globals : locals)[name] = entry.value;
    });
    const after = {...(step.usage?.next || {}), ...(step.usage?.after || {})};
    const {all, pinned} = state.variableFilter;
    const isShown = (name) => all || pinned.has(name);
    const entries = variableEntries(locals, globals, hidden)
        .filter(([name]) => isShown(name))
        .map(([name, value, isGlobal]) => [name, Object.hasOwn(after, name) ? after[name] : value, isGlobal]);
    elements.variables.replaceChildren();
    elements.variables.hidden = !entries.length;
    if (!entries.length) return;

    const isCpp = state.language === "cpp";
    const scalars = entries.filter(([, value]) => isScalarValue(value));
    if (scalars.length) {
        const card = document.createElement("article");
        card.className = "variable-card";
        const header = document.createElement("div");
        header.className = "variable-name";
        header.append(textSpan("單一值", "variable-label"), textSpan(step.function, "type-tag"));
        const rows = document.createElement("div");
        rows.className = "scalar-zone";
        rows.classList.toggle("is-cpp", isCpp);
        scalars.forEach(([name, value, isGlobal]) => {
            if (isGlobal && !rows.querySelector(".scalar-group") && rows.childElementCount) {
                rows.append(textSpan("global", "scalar-group"));
            }
            const row = document.createElement("div");
            row.className = "scalar-row";
            row.dataset.variable = name;
            const content = document.createElement("div");
            content.className = "value-view";
            content.append(renderValue(value, 0));
            if (isCpp) {
                // Read like a C++ declaration: `bool flag false`.
                const declared = cppTypeName(value);
                const type = textSpan(declared.text, "type-tag");
                type.classList.toggle("is-kind", !declared.declared);
                if (!declared.declared) type.dataset.term = "integer";
                row.append(type, textSpan(name, "variable-label"), content);
            } else {
                row.append(textSpan(name, "variable-label"), content, textSpan(displayType(value), "type-tag"));
            }
            rows.append(row);
        });
        card.append(header, rows);
        elements.variables.append(card);
    }
    entries.filter(([, value]) => !isScalarValue(value)).forEach(([name, value, isGlobal]) => {
        const card = document.createElement("article");
        card.className = "variable-card";
        card.dataset.variable = name;
        const header = document.createElement("div");
        header.className = "variable-name";
        const hint = CONTAINER_HINTS[value?.class_name] || "";
        header.append(
            textSpan(name, "variable-label"),
            textSpan([isGlobal ? "global" : "", displayType(value), hint].filter(Boolean).join(" · "), "type-tag"),
        );
        const content = document.createElement("div");
        content.className = "value-view";
        content.append(renderValue(value, 0));
        card.append(header, content);
        elements.variables.append(card);
    });
}

function refreshVariables() {
    const step = state.result?.steps[state.currentStep];
    if (!step) return;
    renderVariables(step, currentVisualization(step));
    // The view's width changed with the picked variables: fit it again.
    state.viewAreas.clear();
    renderAlgorithm(currentVisualization(step));
}

function setVariableFilterOpen(open) {
    if (open && !state.result) return;
    const picker = elements.variableFilter;
    picker.hidden = !open;
    elements.variableFilterButton.setAttribute("aria-expanded", String(open));
    elements.variableFilterButton.classList.toggle("is-open", open);
    if (!open) return;
    renderVariableFilter();
    // Under the button, right edges aligned; above it when there is more room there.
    const box = elements.variableFilterButton.getBoundingClientRect();
    const below = window.innerHeight - box.bottom - 14;
    const above = box.top - 14;
    picker.style.maxHeight = `${Math.max(below, above)}px`;
    picker.style.left = `${Math.max(8, Math.min(box.right - picker.offsetWidth, window.innerWidth - picker.offsetWidth - 8))}px`;
    picker.style.top = below >= Math.min(above, picker.offsetHeight)
        ? `${box.bottom + 6}px`
        : `${box.top - 6 - picker.offsetHeight}px`;
}

// Every variable Variables can list in this trace, first value kept for its type and group.
function filterableVariables() {
    const step = state.result.steps[state.currentStep];
    const hidden = new Set([...(currentVisualization(step)?.uses || []).map(String), ...inputNames(step)]);
    const found = new Map();
    state.result.steps.forEach((item) => {
        variableEntries(item.locals || {}, item.globals || {}, hidden).forEach(([name, value]) => {
            if (!found.has(name)) found.set(name, value);
        });
    });
    const order = variableOrder(state.result);
    return [...found].sort(([left], [right]) => (order.get(left) ?? Infinity) - (order.get(right) ?? Infinity));
}

function renderVariableFilter() {
    const picker = elements.variableFilter;
    const {all, pinned} = state.variableFilter;
    const checkbox = (checked, attributes) => {
        const input = document.createElement("input");
        input.type = "checkbox";
        input.checked = checked;
        Object.assign(input.dataset, attributes.data || {});
        if (attributes.value) input.value = attributes.value;
        return input;
    };
    const title = document.createElement("h3");
    title.textContent = "要顯示哪些變數";
    const allRow = document.createElement("label");
    allRow.className = "variable-filter-all";
    allRow.append(checkbox(all, {data: {role: "all"}}), document.createTextNode("全部顯示（不自動篩選）"));
    picker.replaceChildren(title, allRow);

    const variables = filterableVariables();
    const groups = [["scalar", "單值"], ["container", "陣列與容器"]];
    groups.forEach(([group, label]) => {
        const members = variables.filter(([, value]) => isScalarValue(value) === (group === "scalar"));
        if (!members.length) return;
        const header = document.createElement("div");
        header.className = "variable-filter-group";
        const actions = document.createElement("span");
        [["全勾", "true"], ["全不勾", "false"]].forEach(([text, check]) => {
            const button = document.createElement("button");
            button.type = "button";
            button.className = "variable-filter-link";
            button.textContent = text;
            button.dataset.checkGroup = group;
            button.dataset.check = check;
            actions.append(button);
        });
        header.append(textSpan(label, ""), actions);
        picker.append(header);
        members.forEach(([name, value]) => {
            const item = document.createElement("label");
            item.className = "variable-filter-item";
            const type = state.language === "cpp" ? cppTypeName(value).text : displayType(value);
            item.append(textSpan(name, "variable-filter-name"), textSpan(type, "type-tag"),
                checkbox(pinned.has(name), {value: name, data: {group}}));
            picker.append(item);
        });
    });
    if (!variables.length) picker.append(textSpan("這次執行沒有可以選的變數。", "variable-filter-foot"));
    picker.append(textSpan("勾選的變數會畫在圖的右邊，每一步都在。", "variable-filter-foot"));
}

function changeVariableFilter(event) {
    const input = event.target;
    if (input.dataset.role === "all") state.variableFilter.all = input.checked;
    else if (input.checked) state.variableFilter.pinned.add(input.value);
    else state.variableFilter.pinned.delete(input.value);
    refreshVariables();
}

// The type a C++ variable was declared with (`long long`, `string`), from the tracer's `c_type`.
// Without one only the kind of value is known, so that is what shows (`integer`, never a guessed
// `int` for what may be a `long long`), marked as a kind rather than a declaration.
const CPP_VALUE_KINDS = {int: "integer", float: "floating", str: "text", bool: "bool", none: "pointer"};

function cppTypeName(value) {
    if (value?.c_type) return {text: value.c_type, declared: true};
    return {text: CPP_VALUE_KINDS[value?.type] || displayType(value), declared: false};
}

// C++ spells booleans in lowercase; Python keeps True and False.
function boolText(value) {
    if (state.language === "cpp") return value ? "true" : "false";
    return value ? "True" : "False";
}

// Which end of a decoded C++ container is which.
const CONTAINER_HINTS = {
    queue: "front at index 0",
    stack: "top at the right",
    set: "sorted",
    multiset: "sorted",
    map: "sorted by key",
    multimap: "sorted by key",
    priority_queue: "heap order, top at index 0",
};

function isScalarValue(value) {
    if (["int", "float", "bool", "none", "reference"].includes(value?.type)) return true;
    return value?.type === "str" && value.value.length <= 24;
}

// Every name's position is the order it first appears in the trace, so rows never trade places.
const variableOrders = new WeakMap();

function variableOrder(result) {
    if (!variableOrders.has(result)) {
        const order = new Map();
        result.steps.forEach((step) => {
            [...Object.keys(step.locals || {}), ...Object.keys(step.globals || {})].forEach((name) => {
                if (!order.has(name)) order.set(name, order.size);
            });
        });
        variableOrders.set(result, order);
    }
    return variableOrders.get(result);
}

function variableEntries(locals, globals, hidden) {
    const order = variableOrder(state.result);
    const rank = ([name]) => order.get(name) ?? Infinity;
    // Functions, classes, the `sys` shim, and Python's hidden comprehension iterator (`.0`) are
    // program structure, not state.
    const isNoise = (name, value) => name.startsWith("__") || name.startsWith(".")
        || value?.type === "function"
        || ["type", "module", "SimpleNamespace", "builtin_function_or_method"].includes(value?.class_name);
    // Globals are visible from function frames too, but locals shadow them and come first.
    const frame = Object.entries(locals).sort((left, right) => rank(left) - rank(right));
    const shared = Object.entries(globals)
        .filter(([name]) => !Object.hasOwn(locals, name))
        .sort((left, right) => rank(left) - rank(right));
    return [
        ...frame.map(([name, value]) => [name, value, false]),
        ...shared.map(([name, value]) => [name, value, true]),
    ].filter(([name, value]) => !hidden.has(name) && !isNoise(name, value));
}

function renderValue(value, depth) {
    if (!value) return textSpan("—", "primitive none");
    if (value.type === "reference") {
        const reference = textSpan(referenceText(value.object_id), "reference-value");
        reference.dataset.term = "same list as";
        const target = referenceTarget(value.object_id);
        if (target) {
            reference.dataset.aliasName = target.name;
            reference.dataset.aliasIndex = target.index === null ? "" : String(target.index);
        }
        return reference;
    }
    if (value.type === "str") {
        return textSpan(JSON.stringify(value.value) + truncatedSuffix(value), "primitive str");
    }
    if (["int", "float"].includes(value.type)) {
        return textSpan(numberText(value), "primitive number");
    }
    if (value.type === "bool") {
        return textSpan(boolText(value.value), "primitive bool");
    }
    if (value.type === "none") return textSpan("None", "primitive none");

    if (depth === 0 && isTableValue(value)) return renderTableValue(value);
    if (["list", "tuple", "set", "frozenset"].includes(value.type)) {
        // A pair inside a list reads best as `(1, 2)`, not as a nested row of cells.
        const flatTuple = value.type === "tuple" && (value.items || []).every(isScalarValue);
        if (depth >= 2 || (depth >= 1 && flatTuple)) return textSpan(compactValue(value), "primitive");
        const wrapper = document.createElement("div");
        const array = document.createElement("div");
        array.className = "array-view";
        // A long run of trailing zeros (`dis[100005]` with five nodes) becomes one note.
        const items = value.fill ? (value.items || []).slice(0, value.fill.from) : value.items || [];
        items.forEach((item, index) => {
            const cell = document.createElement("div");
            cell.className = "array-cell";
            cell.dataset.index = String(index);
            const indexNode = document.createElement("div");
            indexNode.className = "array-index";
            indexNode.textContent = value.type === "list" || value.type === "tuple" ? index : "item";
            const itemNode = document.createElement("div");
            itemNode.className = "array-item";
            itemNode.append(renderValue(item, depth + 1));
            cell.append(indexNode, itemNode);
            array.append(cell);
        });
        if (array.childElementCount) wrapper.append(array);
        else if (!value.fill && !value.truncated) wrapper.append(textSpan("empty", "fill-note"));
        if (value.fill) {
            wrapper.append(textSpan(fillNote(value), "fill-note"));
        } else if (value.truncated) {
            wrapper.append(textSpan("… truncated", "truncated-note"));
        }
        return wrapper;
    }

    if (value.type === "dict") {
        if (depth >= 2) return textSpan(compactValue(value), "primitive");
        const dict = document.createElement("div");
        dict.className = "dict-view";
        (value.entries || []).forEach((entry, position) => {
            const row = document.createElement("div");
            row.className = "dict-row";
            const key = document.createElement("div");
            key.className = "dict-key";
            // An object's fields read as plain names (`value`), a dict's keys as values (`"a"`).
            key.textContent = isObjectFields(value) ? String(entry.key?.value) : compactValue(entry.key);
            const item = document.createElement("div");
            item.className = "dict-value";
            item.append(renderValue(entry.value, depth + 1));
            row.append(key, item);
            dict.append(row);
        });
        if (value.truncated) dict.append(textSpan("… truncated", "truncated-note"));
        if (!(value.entries || []).length && !value.truncated) dict.append(textSpan("empty", "fill-note"));
        return dict;
    }

    if (value.type === "range") {
        const range = value.value;
        return textSpan(`range(${range.start}, ${range.stop}, ${range.step})`, "primitive");
    }
    return textSpan(value.value ?? `<${displayType(value)}>`, "primitive");
}


// A 2D array: rows of single values, or C++ character rows (strings that keep NUL cells).
function isTableValue(value) {
    const rows = value?.type === "list" ? value.items || [] : [];
    if (rows.length < 2) return false;
    if (rows.every((row) => row.type === "str")) {
        const widths = new Set(rows.map((row) => row.value.length));
        // A fixed-size C++ char grid before any input arrives: every row is still empty.
        const unread = value.truncated && rows.every((row) => row.value === "");
        return unread || rows.some((row) => row.value.includes("\0")) || (widths.size === 1 && !widths.has(0) && !widths.has(1));
    }
    return rows.every((row) => ["list", "tuple"].includes(row.type) && (row.items || []).every(isScalarValue))
        && rows.some((row) => (row.items || []).length > 1);
}

function isBlankCell(item) {
    return [0, "", "\0", false, null, undefined].includes(item?.value) && item?.type !== "reference";
}

function renderTableValue(value) {
    const rows = value.items.map((row) => (row.type === "str"
        ? [...row.value].map((character) => ({type: "str", value: character}))
        : row.items || []));
    let height = rows.length;
    let width = Math.max(0, ...rows.map((row) => row.length));
    // Fixed-size C++ arrays (dp[1005][1005]) arrive clipped; draw only the part holding data.
    const clipped = value.truncated || value.items.some((row) => row.truncated);
    if (clipped) {
        height = 0;
        width = 0;
        rows.forEach((row, rowIndex) => row.forEach((item, columnIndex) => {
            if (isBlankCell(item)) return;
            height = Math.max(height, rowIndex + 1);
            width = Math.max(width, columnIndex + 1);
        }));
    }
    const wrapper = document.createElement("div");
    if (!height || !width) {
        wrapper.append(textSpan("Every cell read so far is empty", "fill-note"));
        return wrapper;
    }
    const table = document.createElement("div");
    table.className = "table-view";
    table.style.gridTemplateColumns = `auto repeat(${width}, minmax(28px, max-content))`;
    const header = (text) => textSpan(text, "table-index");
    table.append(header(""));
    for (let column = 0; column < width; column++) table.append(header(String(column)));
    for (let row = 0; row < height; row++) {
        table.append(header(String(row)));
        for (let column = 0; column < width; column++) {
            const item = rows[row]?.[column];
            const text = !item || item.value === "\0" ? "" : compactValue(item);
            const cell = textSpan(text, "table-cell");
            cell.dataset.row = String(row);
            table.append(cell);
        }
    }
    wrapper.append(table);
    if (clipped) wrapper.append(textSpan("Only the rows and columns holding data are shown; the array is larger.", "fill-note"));
    return wrapper;
}

function fillNote(value) {
    const length = value.length ?? (value.items || []).length;
    const zero = compactValue(value.fill.value);
    const count = (length - value.fill.from).toLocaleString("en-US");
    if (value.fill.from === 0) return `All ${count} items are ${zero}`;
    return `… the other ${count} items (index ${value.fill.from}–${(length - 1).toLocaleString("en-US")}) are ${zero}`;
}

function textSpan(text, className) {
    const span = document.createElement("span");
    span.className = className;
    span.textContent = text;
    return span;
}

function truncatedSuffix(value) {
    return value.truncated ? "…" : "";
}

function displayType(value) {
    if (value?.type === "reference") return state.objectTypes.get(String(value.object_id)) || "reference";
    return value?.class_name || value?.type || "unknown";
}

function numberText(value) {
    return String(value.value);
}

// An instance of a class the program defined (`Node`), serialized as a dict of its fields.
function isObjectFields(value) {
    return value?.type === "dict" && Boolean(value.class_name) && value.class_name !== "dict";
}

function compactValue(value, depth = 0) {
    if (!value) return "—";
    if (value.type === "reference") return referenceText(value.object_id);
    if (value.type === "str") return JSON.stringify(value.value.length > 18 ? `${value.value.slice(0, 18)}…` : value.value);
    if (value.type === "none") return "None";
    if (["int", "float"].includes(value.type)) return numberText(value);
    if (value.type === "bool") return boolText(value.value);
    if (depth > 0 && containerTypes.has(value.type)) return objectLabel(value.object_id);
    if (["list", "tuple", "set", "frozenset"].includes(value.type)) {
        const brackets = value.type === "tuple" ? ["(", ")"] : value.type === "list" ? ["[", "]"] : ["{", "}"];
        const items = (value.items || []).slice(0, 4).map((item) => compactValue(item, depth + 1));
        if ((value.items || []).length > 4 || value.truncated) items.push("…");
        return `${brackets[0]}${items.join(", ")}${brackets[1]}`;
    }
    if (value.type === "dict") {
        const fieldKey = (entry) => (isObjectFields(value) ? String(entry.key?.value) : compactValue(entry.key, 1));
        const items = (value.entries || []).slice(0, 3).map((entry) => `${fieldKey(entry)}: ${compactValue(entry.value, 1)}`);
        if ((value.entries || []).length > 3 || value.truncated) items.push("…");
        return `${isObjectFields(value) ? value.class_name : ""}{${items.join(", ")}}`;
    }
    if (value.type === "range") return `range(${value.value.start}, ${value.value.stop}, ${value.value.step})`;
    return String(value.value ?? `<${displayType(value)}>`);
}

function indexObjects(steps) {
    state.objectLabels.clear();
    state.objectTypes.clear();
    const counters = new Map();

    const visit = (value) => {
        if (!value || typeof value !== "object") return;
        if (value.object_id !== undefined && value.type !== "reference") {
            const key = String(value.object_id);
            state.objectTypes.set(key, value.type);
            if (!state.objectLabels.has(key)) {
                const display = titleCase(value.type === "object" ? value.class_name : value.type);
                const count = (counters.get(display) || 0) + 1;
                counters.set(display, count);
                state.objectLabels.set(key, `${display} #${count}`);
            }
        }
        (value.items || []).forEach(visit);
        (value.entries || []).forEach((entry) => {
            visit(entry.key);
            visit(entry.value);
        });
    };

    steps.forEach((step) => {
        Object.values(step.locals || {}).forEach(visit);
        Object.values(step.globals || {}).forEach(visit);
    });
}

function objectLabel(objectId) {
    return state.objectLabels.get(String(objectId)) || "Object";
}

// `b = a` makes b a second name for a's list: say so by name, `↪ same list as a`, instead of an
// object number shown nowhere else. A part of another container is named by its path:
// `row = matrix[1]` reads `↪ matrix[1]`, an object's field `↪ head.next`. Falls back to the
// number when no variable reaches the object within a few levels.
function referenceText(objectId) {
    const step = state.result?.steps?.[state.currentStep];
    const scopes = [step?.locals || {}, step?.globals || {}];
    for (const scope of scopes) {
        for (const [name, value] of Object.entries(scope)) {
            if (value?.type !== "reference" && value?.object_id !== undefined && String(value.object_id) === String(objectId)) {
                return `↪ same ${value.type === "dict" ? "dict" : value.type || "object"} as ${name}`;
            }
        }
    }
    for (const scope of scopes) {
        for (const [name, value] of Object.entries(scope)) {
            const path = objectPath(value, objectId, name, 0);
            if (path) return `↪ ${path}`;
        }
    }
    return `↪ ${objectLabel(objectId)}`;
}

// The variable holding `objectId` and, for a part of it, the first index (`matrix[1]` → matrix, 1),
// so hovering `row ↪ matrix[1]` can light up that row wherever matrix is drawn.
function referenceTarget(objectId) {
    const text = referenceText(objectId).replace(/^↪ (same \w+ as )?/, "");
    const match = text.match(/^([A-Za-z_]\w*)(?:\[(\d+)\])?/);
    if (!match || text.startsWith("Object") || /^(List|Dict|Tuple|Set) #/.test(text)) return null;
    return {name: match[1], index: match[2] === undefined ? null : Number(match[2])};
}

function aliasTargets(name, index) {
    const found = [];
    // The algorithm view, when it draws that variable: a grid row, or one bar / cell.
    if (elements.algorithmView.dataset.view === name) {
        const selector = index === null
            ? ".algorithm-cell, .array-column, .cells-item"
            : `.algorithm-cell[data-row="${index}"], .array-column[data-index="${index}"], .cells-item[data-index="${index}"]`;
        found.push(...elements.algorithmView.querySelectorAll(selector));
    }
    // Its card in Variables: that entry, or that row of a table.
    const card = elements.variables.querySelector(`[data-variable="${CSS.escape(name)}"]`);
    if (card) {
        if (index === null) found.push(card);
        else found.push(...card.querySelectorAll(`.array-cell[data-index="${index}"], .table-cell[data-row="${index}"]`));
    }
    return found;
}

let aliasLit = [];
document.addEventListener("mouseover", (event) => {
    const reference = event.target.closest?.("[data-alias-name]");
    aliasLit.forEach((element) => element.classList.remove("is-alias-target"));
    aliasLit = reference
        ? aliasTargets(reference.dataset.aliasName, reference.dataset.aliasIndex === "" ? null : Number(reference.dataset.aliasIndex))
        : [];
    aliasLit.forEach((element) => element.classList.add("is-alias-target"));
});

// Where `objectId` sits inside `value`, written as code (`matrix[1]`, `head.next`), or null.
function objectPath(value, objectId, path, depth) {
    if (!value || value.type === "reference" || depth > 3) return null;
    if (depth > 0 && value.object_id !== undefined && String(value.object_id) === String(objectId)) return path;
    if (Array.isArray(value.items)) {
        for (let index = 0; index < value.items.length; index += 1) {
            const found = objectPath(value.items[index], objectId, `${path}[${index}]`, depth + 1);
            if (found) return found;
        }
    }
    if (Array.isArray(value.entries)) {
        // An object's fields read as `.name`; a dict's keys as `[key]`.
        const isObject = value.type === "dict" && value.class_name && value.class_name !== "dict";
        for (const entry of value.entries) {
            const key = entry.key?.value;
            const step = isObject ? `.${key}` : `[${compactValue(entry.key)}]`;
            const found = objectPath(entry.value, objectId, `${path}${step}`, depth + 1);
            if (found) return found;
        }
    }
    return null;
}

function titleCase(value) {
    const text = String(value || "object");
    return text.charAt(0).toUpperCase() + text.slice(1);
}

function svgElement(tag, attributes = {}) {
    const element = document.createElementNS(SVG_NS, tag);
    Object.entries(attributes).forEach(([name, value]) => element.setAttribute(name, value));
    return element;
}

function enableSvgNodeDragging({
    svg,
    nodeElements,
    positions,
    updateEdges,
    positionStore,
    nodeWidth,
    nodeHeight,
    centered,
}) {
    let drag = null;
    const viewBox = svg.viewBox.baseVal;
    // The screen CTM accounts for CSS scaling and preserveAspectRatio letterboxing,
    // so the dragged node stays under the pointer at any rendered size.
    const pointerPosition = (event) => {
        const matrix = svg.getScreenCTM();
        if (!matrix) return {x: 0, y: 0};
        const point = new DOMPoint(event.clientX, event.clientY).matrixTransform(matrix.inverse());
        return {x: point.x, y: point.y};
    };
    const finish = (event, group) => {
        if (!drag || drag.pointerId !== event.pointerId) return;
        drag = null;
        group.classList.remove("dragging");
        if (group.hasPointerCapture(event.pointerId)) group.releasePointerCapture(event.pointerId);
    };

    nodeElements.forEach((group, nodeId) => {
        group.addEventListener("pointerdown", (event) => {
            if (event.button !== 0 || drag) return;
            const point = pointerPosition(event);
            const position = positions.get(nodeId);
            drag = {
                nodeId,
                pointerId: event.pointerId,
                offsetX: point.x - position.x,
                offsetY: point.y - position.y,
            };
            // Raise the node before capturing: re-inserting a captured element can release capture.
            group.parentNode.append(group);
            group.classList.add("dragging");
            group.setPointerCapture(event.pointerId);
            event.preventDefault();
        });
        group.addEventListener("pointermove", (event) => {
            if (!drag || drag.nodeId !== nodeId || drag.pointerId !== event.pointerId) return;
            const point = pointerPosition(event);
            const halfWidth = centered ? nodeWidth / 2 : 0;
            const halfHeight = centered ? nodeHeight / 2 : 0;
            const minX = centered ? halfWidth : 4;
            const minY = centered ? halfHeight : 4;
            const maxX = viewBox.width - (centered ? halfWidth : nodeWidth) - 4;
            const maxY = viewBox.height - (centered ? halfHeight : nodeHeight) - 4;
            const position = {
                x: Math.min(Math.max(minX, point.x - drag.offsetX), maxX),
                y: Math.min(Math.max(minY, point.y - drag.offsetY), maxY),
            };
            positions.set(nodeId, position);
            positionStore.set(nodeId, {...position});
            group.setAttribute("transform", `translate(${position.x} ${position.y})`);
            updateEdges();
        });
        group.addEventListener("pointerup", (event) => finish(event, group));
        group.addEventListener("pointercancel", (event) => finish(event, group));
        group.addEventListener("lostpointercapture", (event) => finish(event, group));
    });
}

function truncate(text, maxLength) {
    const value = String(text ?? "");
    return value.length > maxLength ? `${value.slice(0, maxLength - 1)}…` : value;
}

function renderOutput(stdout) {
    elements.stdout.replaceChildren();
    if (stdout) {
        elements.stdout.textContent = stdout;
        // The panel shows three lines, so keep the newest output in view.
        elements.stdout.scrollTop = elements.stdout.scrollHeight;
    } else {
        const placeholder = document.createElement("span");
        placeholder.className = "output-placeholder";
        placeholder.textContent = "No output yet.";
        elements.stdout.append(placeholder);
    }
}

function renderRuntimeMessage(step) {
    if (!step.exception) {
        const hidden = hiddenStepsNote(step);
        if (hidden) setMessage(hidden.text, hidden.kind);
        else setMessage(cappedNote(step), "note");
        return;
    }
    const {type, message} = step.exception;
    if (lineProblem(step) === "timeout") {
        if (type === "StepLimitExceeded") {
            // The step limit is the page's own, and says nothing about the time limit of a judge.
            setMessage(`步數太多，停在第 ${step.line} 行，只顯示前 ${state.result.steps.length} 步。`
                + "這不代表會 TLE：可能是無窮迴圈，也可能只是測資太大，請用更小的測資。", "tle");
            return;
        }
        setMessage(`TLE at line ${step.line}: ${message || "the program ran too long"}. This is where it was running when it stopped.\n`
            + (type === "TimeoutError" ? "這個時間包含記錄每一步，程式本身不一定這麼慢。" : "")
            + `只顯示到停止前的 ${state.result.steps.length} 步，請用更小的測資。`, "tle");
        return;
    }
    // A Python exception that unwound through callers names the line that raised it.
    const origin = step.exception.origin;
    const raised = origin ? ` (raised at line ${origin.line} in ${origin.function})` : "";
    const hint = step.exception.hint ? `\n${step.exception.hint}` : "";
    setMessage(`RE at line ${step.line}: ${type}: ${message || "No message"}${raised}${hint}`);
}

// A Python program may run past the recorded steps (`total_steps`): the last recorded step
// says how the rest of the run ended.
function hiddenStepsNote(step) {
    const result = state.result;
    if (!result || step !== result.steps[result.steps.length - 1]) return null;
    const shown = `只顯示前 ${result.steps.length} 步`;
    if (result.status === "timeout") {
        return {kind: "tle", text: `TLE：${shown}；程式超過時間限制還沒結束，已停止。可能是無窮迴圈，也可能只是測資太大。`};
    }
    if (!result.total_steps) return null;
    if (result.status === "exception") {
        const when = result.more_steps ? `超過 ${result.total_steps} 步後` : `到第 ${result.total_steps} 步時`;
        const where = result.error.line ? `在第 ${result.error.line} 行` : "";
        return {kind: "error", text: `${shown}；程式執行${when}${where}發生 RE：${result.error.type}: ${result.error.message}`};
    }
    return {kind: "note", text: `${shown}；程式共執行${result.more_steps ? "超過" : ""} ${result.total_steps} 步，正常結束，輸出是完整的。想看完整過程請用更小的測資。`};
}

function renderAlgorithmProfile(profile) {
    const algorithm = profile || {
        name: "General Python execution",
        confidence: 0,
        evidence: [],
    };
    elements.algorithmName.textContent = algorithm.name;
    if (algorithm.choice) {
        elements.algorithmConfidence.textContent = "picked before Run";
        elements.algorithmConfidence.dataset.term = "picked before Run";
        elements.algorithmConfidence.className = "confidence-badge";
        elements.algorithmEvidence.textContent = "";
        return;
    }
    // The name is a guess from code patterns; its score is a ranking, not a probability, so no
    // percentage is shown as if it were one.
    elements.algorithmConfidence.textContent = "guessed from the code";
    elements.algorithmConfidence.dataset.term = "guessed from the code";
    elements.algorithmConfidence.className = "confidence-badge";
    elements.algorithmEvidence.textContent = (algorithm.evidence || []).join(", ") || "No specialized pattern matched";
}

function renderAlgorithm(visualization) {
    elements.algorithmView.replaceChildren();
    elements.algorithmView.className = "algorithm-canvas";
    // Which variable is drawn, so a reference to it (`row ↪ matrix[1]`) can light up its part.
    elements.algorithmView.dataset.view = visualization?.name || "";
    if (visualization?.pending) {
        renderAlgorithmWaiting(`Running the program again to draw ${visualization.name}…`);
        return;
    }
    if (!visualization) {
        renderAlgorithmWaiting("No visualization state is available for this step.");
        return;
    }
    if ("waiting" in visualization) {
        renderAlgorithmWaiting(visualization.renderer === "recursion_tree"
            ? `還沒有遞迴呼叫，請往後拉步驟（第 ${visualization.first_step + 1} 步開始有）。`
            : `${visualization.waiting} 還沒有資料，請往後拉步驟（第 ${visualization.first_step + 1} 步開始有）。`);
        return;
    }
    if ("missing" in visualization) {
        // The picked variable never had data: say so rather than draw a guess (the user's choice).
        renderAlgorithmWaiting(
            visualization.renderer === "recursion_tree" ? "這次執行沒有遞迴呼叫，按 Edit code 換一個演算法。"
                : visualization.missing ? `${visualization.missing} 在執行中沒有資料，按 Edit code 換變數。`
                    : "程式碼裡找不到可以畫的變數，按 Edit code 換一個演算法或變數。",
        );
        return;
    }
    const renderers = {
        grid: renderGridAlgorithm,
        array: renderArrayAlgorithm,
        merge: renderMergeAlgorithm,
        cells: renderCellsAlgorithm,
        graph: renderGraphAlgorithm,
        stack: renderStackAlgorithm,
        queue: renderQueueAlgorithm,
        linked_list: renderLinkedListAlgorithm,
        recursion_tree: renderRecursionTreeAlgorithm,
        call_tree: renderCallTreeAlgorithm,
        execution: renderExecutionAlgorithm,
    };
    // BFS: the queue sits above Auto's graph or grid (the user's layout). Its row stays, empty,
    // on steps without it, so the drawing under it does not move.
    state.drawingKey = viewKey(visualization);
    const run = runCompanion();
    const companion = visualization.container || run?.empty;
    const draw = () => (renderers[visualization.renderer] || renderExecutionAlgorithm)(visualization);
    elements.companionLayout.hidden = !companion;
    if (!companion) {
        draw();
        return;
    }
    // Left of the drawing (a column) or above it (a row), as wide or tall as the Run's fullest
    // queue, so the drawing beside it never moves.
    const layout = state.companionLayout;
    const side = layout === "side";
    elements.algorithmView.classList.toggle("has-side-companion", side);
    if (!(layout in run)) {
        const fullest = queueCompanion(run.fullest, side);
        elements.algorithmView.append(fullest);
        run[layout] = side ? fullest.offsetWidth : fullest.offsetHeight;
        fullest.remove();
    }
    const box = queueCompanion(companion, side);
    // A fixed width beside the drawing: the size line wraps when a step adds a legend.
    box.style[side ? "width" : "minHeight"] = `${run[layout]}px`;
    elements.algorithmView.append(box);
    if (!side) {
        draw();
        return;
    }
    // The renderers draw into and measure `elements.algorithmView`: point it at the right part.
    const canvas = elements.algorithmView;
    const main = document.createElement("div");
    main.className = "companion-main";
    canvas.append(main);
    elements.algorithmView = main;
    try {
        draw();
    } finally {
        elements.algorithmView = canvas;
    }
}

function setupCompanionLayout() {
    elements.companionLayout.addEventListener("click", (event) => {
        const button = event.target.closest("button[data-layout]");
        if (!button || button.dataset.layout === state.companionLayout) return;
        state.companionLayout = button.dataset.layout;
        elements.companionLayout.querySelectorAll("button").forEach((item) => {
            item.setAttribute("aria-pressed", String(item === button));
        });
        // The drawing has a new area: fit it again.
        state.viewAreas.clear();
        if (state.result?.steps.length) renderStep();
    });
}

function viewKey(visualization) {
    return `${visualization.renderer}:${visualization.name || ""}`;
}

// This view's visualizations on every step of the Run.
function runViews() {
    return (state.result?.steps || []).map(currentVisualization)
        .filter((other) => other && viewKey(other) === state.drawingKey);
}

// A line of readouts under the view's size line (`meta`, already on the page). It is as tall
// as its longest version in the Run, blank on steps without any, so the drawing never moves.
function steadyReadouts(meta, name, texts, textsOf) {
    const build = (items) => {
        const reads = document.createElement("div");
        reads.className = "algorithm-readouts grid-readouts";
        (items.length ? items : [" "]).forEach((text) => reads.append(textSpan(text, "algorithm-readout")));
        return reads;
    };
    const key = `${state.drawingKey}:${name}`;
    if (!state.viewCompanions.has(key)) {
        const longest = runViews().map(textsOf)
            .reduce((best, items) => (items.join(" ").length > best.join(" ").length ? items : best), []);
        let height = 0;
        if (longest.length) {
            const probe = build(longest);
            meta.append(probe);
            height = probe.offsetHeight;
            probe.remove();
        }
        state.viewCompanions.set(key, height);
    }
    const height = state.viewCompanions.get(key);
    if (!height && !texts.length) return;
    const reads = build(texts);
    reads.style.minHeight = `${height}px`;
    meta.append(reads);
}

// The queue this view draws on some step of the Run: its fullest state and an empty copy, or null.
function runCompanion() {
    const key = state.drawingKey;
    if (!state.viewCompanions.has(key)) {
        const found = runViews().map((other) => other.container).filter(Boolean);
        const fullest = found.reduce((best, item) => ((item.entries || []).length > (best.entries || []).length ? item : best), found[0]);
        state.viewCompanions.set(key, fullest ? {
            fullest,
            empty: {...fullest, entries: [], values: [], size: 0, reading: [], added: [], written: [], carried: false},
        } : null);
    }
    return state.viewCompanions.get(key);
}

function setupViewZoom() {
    const zoom = (factor) => {
        state.viewZoom = Math.min(3, Math.max(0.4, state.viewZoom * factor));
        elements.algorithmView.style.setProperty("--view-zoom", state.viewZoom.toFixed(3));
    };
    document.getElementById("view-zoom-in").addEventListener("click", () => zoom(1.2));
    document.getElementById("view-zoom-out").addEventListener("click", () => zoom(1 / 1.2));
}

function renderAlgorithmWaiting(message) {
    const waiting = document.createElement("div");
    waiting.className = "algorithm-waiting";
    waiting.textContent = message;
    elements.algorithmView.append(waiting);
}

function renderGridAlgorithm(view) {
    if (!view.ready) {
        renderAlgorithmWaiting("Waiting for the program to construct its 2D state…");
        return;
    }
    const rows = view.rows || [];
    const columns = Math.max(0, ...rows.map((row) => row.length));
    const meta = document.createElement("div");
    meta.className = "algorithm-meta";
    const dimensions = document.createElement("span");
    // The drawing has its final size from the start; the text says how much the program has now.
    const [height, width] = view.size || [rows.length, columns];
    dimensions.textContent = `${view.name || "grid"}, ${height} × ${width}${view.truncated ? ", clipped" : ""}`;
    addViewState(dimensions, view);
    // Only the marks this step really has are explained.
    const marked = (cells) => (cells || []).some((row) => (Array.isArray(row) ? row.some(Boolean) : Boolean(row)));
    const legend = [
        ["visited", "Visited", marked(view.visited)],
        ["frontier", "Frontier", marked(view.frontier)],
        ["active", "Current", marked(view.active) || view.current_row !== undefined],
        ["written", "Changed", marked(view.written)],
        ["wall", "Blocked", marked(view.walls)],
    ].filter(([, , shown]) => shown).map(([kind, label]) => [kind, label]);
    meta.append(dimensions);
    if (legend.length) meta.append(algorithmLegend(legend));
    // The cells the code holds, as numbers. The queue's order is in Variables (user's choice).
    const written = new Set((view.written || []).map((cell) => `${cell.row}:${cell.column}`));

    const visited = new Set();
    (view.visited || []).forEach((row, rowIndex) => {
        row.forEach((cell, columnIndex) => {
            if (cell) visited.add(`${rowIndex}:${columnIndex}`);
        });
    });
    const frontier = new Set((view.frontier || []).map((cell) => `${cell.row}:${cell.column}`));
    const walls = new Set((view.walls || []).map((cell) => `${cell.row}:${cell.column}`));
    const active = new Map((view.active || []).map((cell) => [`${cell.row}:${cell.column}`, cell.role]));

    // Measure the space left under the legend, then pick the largest cell that fits it.
    elements.algorithmView.append(meta);
    steadyReadouts(meta, "coordinates", view.coordinates || [], (other) => other.coordinates || []);
    const area = algorithmViewArea(meta);
    const gap = 3;
    // Characters picked for Array simulation (`plain`): row and column indexes around the cells.
    const indexWidth = 22;
    const reserved = view.plain ? indexWidth + gap : 0;
    const fitted = Math.floor(Math.min(
        (area.width - reserved - gap * (columns - 1)) / Math.max(1, columns),
        (area.height - reserved - gap * (rows.length - 1)) / Math.max(1, rows.length),
    ));
    const cellSize = Math.max(24, Math.min(80, fitted));

    // Shrink the text when the longest value would not fit inside a cell (for example a dp table).
    const longestText = Math.max(1, ...rows.flat().map((value) => gridCellText(value).length));
    const fontSize = Math.max(9, Math.min(cellSize * 0.38, (cellSize - 6) / (longestText * 0.62)));

    const grid = document.createElement("div");
    grid.className = "algorithm-grid";
    grid.style.setProperty("--cell", `${cellSize}px`);
    grid.style.setProperty("--cell-font", `${fontSize.toFixed(1)}px`);
    grid.style.gridTemplateColumns = `${view.plain ? `${indexWidth}px ` : ""}repeat(${columns}, ${cellSize}px)`;
    if (view.plain) {
        grid.append(textSpan("", "grid-index"));
        for (let column = 0; column < columns; column += 1) grid.append(textSpan(String(column), "grid-index"));
    }
    rows.forEach((row, rowIndex) => {
        if (view.plain) grid.append(textSpan(String(rowIndex), "grid-index"));
        row.forEach((value, columnIndex) => {
            const key = `${rowIndex}:${columnIndex}`;
            const cell = document.createElement("div");
            cell.className = "algorithm-cell";
            cell.dataset.row = String(rowIndex);
            if (walls.has(key)) cell.classList.add("wall");
            if (visited.has(key)) cell.classList.add("visited");
            if (frontier.has(key)) cell.classList.add("frontier");
            if (rowIndex === view.current_row) cell.classList.add("scan");
            if (active.has(key)) cell.classList.add(active.get(key));
            if (written.has(key)) cell.classList.add("written");
            cell.textContent = gridCellText(value);
            cell.title = `row ${rowIndex}, column ${columnIndex}: ${value === "\0" ? "unset" : String(value)}`;
            grid.append(cell);
        });
    });
    elements.algorithmView.append(grid);
}


// Booleans read as T/F so a visited table fits in its cells; `.` cells read as a dot.
// NUL is a C++ char cell nothing has written yet (a[i][0] of a 1-indexed grid): left blank.
function gridCellText(value) {
    if (value === true) return "T";
    if (value === false) return "F";
    if (value === "\0") return "";
    return String(value) === "." ? "·" : String(value);
}

// The area a view is fitted to: measured on its first drawing in this Run, then kept.
function algorithmViewArea(meta = null) {
    const key = `${state.drawingKey}:${meta ? "meta" : "whole"}`;
    if (!state.viewAreas.has(key)) state.viewAreas.set(key, measureViewArea(meta));
    return state.viewAreas.get(key);
}

function measureViewArea(meta) {
    const style = getComputedStyle(elements.algorithmView);
    // Fractional heights, and 1px spare: a drawing that overshoots by a rounding error brings in
    // a scrollbar, which narrows the view and brings in the other one.
    const metaHeight = meta ? meta.getBoundingClientRect().height + parseFloat(getComputedStyle(meta).marginBottom) : 0;
    const companion = elements.algorithmView.querySelector(".queue-companion");
    const companionHeight = companion ? companion.getBoundingClientRect().height + parseFloat(getComputedStyle(companion).marginBottom) : 0;
    return {
        width: elements.algorithmView.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight) - 1,
        height: Math.floor(elements.algorithmView.clientHeight - parseFloat(style.paddingTop) - parseFloat(style.paddingBottom) - metaHeight - companionHeight - 1),
    };
}

// Beside a view's name and size: why the drawing is not simply the variable's value now.
function addViewState(summary, view) {
    const note = view.carried ? "last known state" : view.sorting ? "sorting…" : "";
    if (!note) return;
    summary.textContent += `, ${note}`;
    summary.dataset.term = note;
}

function algorithmLegend(items) {
    const legend = document.createElement("div");
    legend.className = "algorithm-legend";
    items.forEach(([className, label, term]) => {
        const item = document.createElement("span");
        item.className = "legend-item";
        const swatch = document.createElement("span");
        swatch.className = `legend-swatch ${className}`;
        const text = document.createElement("span");
        text.textContent = label;
        item.dataset.term = term || label;
        item.append(swatch, text);
        legend.append(item);
    });
    return legend;
}

function renderArrayAlgorithm(view) {
    if (!view.ready) {
        renderAlgorithmWaiting("Waiting for a numeric sequence to appear…");
        return;
    }
    const values = view.values || [];
    // Entries the highlighted line pushed are blue on this step only.
    const added = new Set(view.added || []);
    const texts = values.map(String);
    // "Infinity" placeholders (INF = 1e9) are drawn apart and do not set the scale.
    const infinite = new Set(view.infinite || []);
    const finite = values.map(Number).filter((value, index) => !infinite.has(index) && Number.isFinite(value));
    // Merge rows share one scale and column width (`scale`, `columns`), so bars compare across rows.
    const highest = Math.max(0, ...finite, ...(view.scale || []));
    const lowest = Math.min(0, ...finite, ...(view.scale || []));
    const done = new Set(view.done || []);
    const markers = new Map();
    (view.markers || []).forEach((marker) => {
        if (!markers.has(marker.index)) markers.set(marker.index, []);
        markers.get(marker.index).push(marker);
    });
    const written = new Set(view.written || []);
    const reading = new Set(view.reading || []);

    const meta = indexedViewMeta(view, values.length);
    elements.algorithmView.append(meta);
    const area = algorithmViewArea(meta);
    const columnGap = 8;
    const chartPadding = {x: 36, y: 48};
    // Index label, marker row, and the gaps between them.
    const footSpace = 46;
    const slots = Math.max(values.length, view.columns || 0);
    const columnWidth = Math.max(26, Math.min(72, Math.floor(
        (area.width - chartPadding.x - columnGap * (slots - 1)) / Math.max(1, slots),
    )));
    // A label wider than its column is turned on its side instead of overlapping its neighbours.
    const longest = Math.max(1, ...values.map((value, index) => (infinite.has(index) ? 1 : texts[index].length)));
    const vertical = longest * 8 > columnWidth;
    const labelRoom = vertical ? Math.min(150, longest * 8 + 6) : 20;
    const plotHeight = Math.max(80, area.height - chartPadding.y - footSpace);
    // Positive bars rise from the zero line and negative ones hang below it.
    const barRoom = Math.max(40, plotHeight - labelRoom * (lowest < 0 ? 2 : 1));
    const span = Math.max(1, highest - lowest);
    const upper = labelRoom + (barRoom * highest) / span;
    const lower = lowest < 0 ? (barRoom * -lowest) / span + labelRoom : 0;
    const barHeight = (value) => (value === 0 ? 0 : Math.max(3, (Math.abs(value) / span) * barRoom));

    const chart = document.createElement("div");
    chart.className = "array-visualizer";
    chart.classList.toggle("vertical-values", vertical);
    chart.style.setProperty("--column", `${columnWidth}px`);
    values.forEach((value, index) => {
        const column = document.createElement("div");
        column.className = "array-column";
        column.dataset.index = String(index);
        const indexMarkers = markers.get(index) || [];
        indexMarkers.forEach((marker) => column.classList.add(marker.role));
        if (reading.has(index)) column.classList.add("reading");
        if (written.has(index)) column.classList.add("written");
        if (added.has(index)) column.classList.add("added");
        if (done.has(index)) column.classList.add("done");
        const plot = document.createElement("div");
        plot.className = "array-plot";
        plot.style.height = `${upper + lower}px`;
        plot.style.setProperty("--zero", `${upper}px`);
        const label = document.createElement("span");
        label.className = "array-value";
        const bar = document.createElement("div");
        bar.className = "array-bar";
        const number = Number(value);
        if (infinite.has(index) || !Number.isFinite(number)) {
            // Shown as ∞ at a fixed height; the exact placeholder is in the tooltip.
            column.classList.add("infinite");
            label.textContent = "∞";
            label.title = texts[index];
            bar.style.height = `${Math.max(12, (upper - labelRoom) * 0.5)}px`;
            bar.style.bottom = `${lower}px`;
            label.style.bottom = `${lower + Math.max(12, (upper - labelRoom) * 0.5) + 4}px`;
        } else {
            const height = barHeight(number);
            label.textContent = texts[index];
            label.title = texts[index];
            bar.style.height = `${height}px`;
            if (number < 0) {
                column.classList.add("negative");
                bar.style.top = `${upper}px`;
                label.style.top = `${upper + height + 4}px`;
            } else {
                bar.style.bottom = `${lower}px`;
                label.style.bottom = `${lower + height + 4}px`;
            }
        }
        plot.append(bar, label);
        const indexNode = document.createElement("span");
        indexNode.className = "array-index";
        const itemLabel = view.labels?.[index];
        indexNode.textContent = itemLabel === undefined || itemLabel === null
            ? String(index)
            : `#${itemLabel}`;
        if (itemLabel !== undefined && itemLabel !== null) {
            indexNode.title = `sorted position ${index} · original index ${itemLabel}`;
        }
        column.append(plot, indexNode);
        if (indexMarkers.length) {
            const marker = document.createElement("span");
            marker.className = "array-marker";
            marker.textContent = indexMarkers.map((item) => item.label).join(",");
            column.append(marker);
        }
        chart.append(column);
    });
    elements.algorithmView.append(chart);
}

// Merge sort (approved mockup merge-mock.png, option A): the call, then one bar row each for
// the two halves and the list they are merged into (or this call's array before it splits).
function renderMergeAlgorithm(view) {
    if (!view.ready) {
        renderAlgorithmWaiting("Waiting for the array to appear…");
        return;
    }
    const canvas = elements.algorithmView;
    const key = state.drawingKey;
    const rows = view.rows || [];
    const numbers = rows.flatMap((row) => (row.values || []).map(Number).filter(Number.isFinite));
    const scale = [Math.max(0, ...numbers), Math.min(0, ...numbers)];
    const columns = Math.max(0, ...rows.map((row) => (row.values || []).length));
    const box = document.createElement("div");
    box.className = "merge-rows";
    if (view.call) box.append(textSpan(view.call, "merge-call"));
    // Every row is in place before any is measured, so each gets its share of the height.
    const parts = rows.map(() => {
        const part = document.createElement("div");
        part.className = "merge-row";
        return part;
    });
    box.append(...parts);
    canvas.append(box);
    rows.forEach((row, index) => {
        const part = parts[index];
        // renderArrayAlgorithm draws into and measures `elements.algorithmView`: point it here.
        elements.algorithmView = part;
        state.drawingKey = `${key}:merge${rows.length}:${index}`;
        try {
            const draw = row.renderer === "cells" ? renderCellsAlgorithm : renderArrayAlgorithm;
            // Quicksort's one row: every entry named after its part, the pivot in yellow.
            const parts = row.groups && {
                markers: row.groups.map((label, at) => ({index: at, label, role: "part"})),
                reading: row.groups.flatMap((label, at) => (label === row.pivot ? [at] : [])),
            };
            draw({...row, ...parts, scale, columns, carried: row.carried || view.carried});
        } finally {
            elements.algorithmView = canvas;
            state.drawingKey = key;
        }
    });
}

// Summary and read/write legend shared by the bar and cell views.
function indexedViewMeta(view, count) {
    const meta = document.createElement("div");
    meta.className = "algorithm-meta";
    const summary = document.createElement("span");
    // A list too long to read whole says how much is drawn: `a, 0–49 of 80`.
    const size = view.length
        ? `0–${count - 1} of ${view.length} items (the rest was not read)`
        : count ? `${count} items${view.truncated ? ", clipped" : ""}` : "empty";
    summary.textContent = `${view.name || "array"}, ${size}`;
    if (view.truncated || view.length) summary.dataset.term = "clipped";
    addViewState(summary, view);
    (view.beyond || []).forEach((entry) => {
        summary.append(textSpan(`${entry.label} = ${entry.index} is past the drawn part`, "beyond-note"));
    });
    const details = document.createElement("div");
    details.className = "algorithm-meta-details";
    // The legend explains the Reading and Changed marks, so it only shows while this step has some.
    const legend = [];
    if (view.pivot) legend.push(["active", `基準值 ${view.pivot}`, "Pivot"]);
    else if (view.reading?.length) legend.push(["active", "Reading"]);
    if (view.written?.length) legend.push(["written", "Changed"]);
    if (view.added?.length) legend.push(["added", "New"]);
    if (view.done?.length) legend.push(["done", `已放進 ${view.done_into}`, "Merged"]);
    if (legend.length) details.append(algorithmLegend(legend));
    meta.append(summary, details);
    return meta;
}

function renderCellsAlgorithm(view) {
    if (!view.ready) {
        renderAlgorithmWaiting("Waiting for this list to appear…");
        return;
    }
    const values = view.values || [];
    const added = new Set(view.added || []);
    const markers = new Map();
    (view.markers || []).forEach((marker) => {
        if (!markers.has(marker.index)) markers.set(marker.index, []);
        markers.get(marker.index).push(marker);
    });
    const written = new Set(view.written || []);
    const done = new Set(view.done || []);

    const meta = indexedViewMeta(view, values.length);
    elements.algorithmView.append(meta);
    // Fit every cell on one row when there is room; long lists wrap onto more rows.
    const area = algorithmViewArea(meta);
    const gap = 4;
    const longest = Math.max(1, ...values.map((value) => String(value).length));
    const minimumWidth = Math.min(160, Math.max(44, longest * 9 + 16));
    const cellWidth = Math.max(minimumWidth, Math.min(96, Math.floor(
        (area.width - gap * (values.length - 1)) / Math.max(1, values.length),
    )));

    const row = document.createElement("div");
    row.className = "cells-view";
    row.style.setProperty("--cell-width", `${cellWidth}px`);
    values.forEach((value, index) => {
        const item = document.createElement("div");
        item.className = "cells-item";
        item.dataset.index = String(index);
        const indexMarkers = markers.get(index) || [];
        indexMarkers.forEach((marker) => item.classList.add(marker.role));
        if (view.reading?.includes(index)) item.classList.add("reading");
        if (written.has(index)) item.classList.add("written");
        if (added.has(index)) item.classList.add("added");
        if (done.has(index)) item.classList.add("done");
        const indexNode = document.createElement("span");
        indexNode.className = "cells-index";
        indexNode.textContent = String(index);
        const valueNode = document.createElement("span");
        valueNode.className = "cells-value";
        valueNode.textContent = String(value);
        valueNode.title = String(value);
        const markerNode = document.createElement("span");
        markerNode.className = "cells-marker";
        markerNode.textContent = indexMarkers.map((marker) => marker.label).join(",");
        item.append(indexNode, valueNode, markerNode);
        row.append(item);
    });
    elements.algorithmView.append(row);
}

// Stack and Queue views (mockup approved 2026-11-11). The backend picks the drawn `entries`
// (a stack's 10 nearest the top, a long queue's first 6 and last 2) and the marks.
function renderStackAlgorithm(view) {
    if (!view.ready) {
        renderAlgorithmWaiting("Waiting for this stack to appear…");
        return;
    }
    elements.algorithmView.append(containerMeta(view), stackBody(view));
}

function renderQueueAlgorithm(view) {
    if (!view.ready) {
        renderAlgorithmWaiting("Waiting for this queue to appear…");
        return;
    }
    elements.algorithmView.append(containerMeta(view), queueBody(view));
}

function queueCompanion(view, side = false) {
    const box = document.createElement("div");
    box.className = "queue-companion";
    // A stack is drawn upright either way; a queue beside the drawing becomes a column.
    box.append(containerMeta(view), view.renderer === "stack" ? stackBody(view) : side ? queueColumn(view) : queueBody(view));
    return box;
}

// A queue as a column: the front (popped next) on top, the newest entry at the bottom.
function queueColumn(view) {
    const entries = view.entries || [];
    const body = document.createElement("div");
    body.className = "queue-column";
    body.append(textSpan("↑ pop (front)", "container-tag queue-end"));
    if (!entries.length) body.append(textSpan("empty", "container-tag"));
    entries.forEach((entry, position) => {
        const gap = position ? entry.index - entries[position - 1].index - 1 : 0;
        if (gap > 0) body.append(textSpan(`… ${gap} …`, "container-tag"));
        body.append(containerCell(view, entry));
    });
    body.append(textSpan("↑ push (back)", "container-tag queue-end"));
    return body;
}

function containerMeta(view, size = `size ${view.size}`) {
    const meta = document.createElement("div");
    meta.className = "algorithm-meta";
    const summary = textSpan(`${view.name}, ${size}`, "");
    addViewState(summary, view);
    const details = document.createElement("div");
    details.className = "algorithm-meta-details";
    const legend = [];
    if (view.reading?.length) legend.push(["reading", "Reading"]);
    if (view.added?.length) legend.push(["added", "New"]);
    if (view.written?.length) legend.push(["written", "Changed"]);
    if (legend.length) details.append(algorithmLegend(legend));
    meta.append(summary, details);
    return meta;
}

// Linked List view (mockup approved 2026-11-11): one row per chain the backend found, each
// node `[value | •]` with its pointer variables above it; `∅` ends a list, a cycle gets a
// line back under the row, `… N …` is the folded middle of a long list.
function renderLinkedListAlgorithm(view) {
    if (!view.ready) {
        renderAlgorithmWaiting("Waiting for a linked list node to appear…");
        return;
    }
    elements.algorithmView.append(containerMeta(view, `${view.size}${view.partial ? "+" : ""} node${view.size === 1 && !view.partial ? "" : "s"}`));
    const rows = (view.rows || []).map((row) => {
        const line = document.createElement("div");
        line.className = "list-view";
        const boxes = {};
        row.items.forEach((item, position) => {
            if (position) line.append(listArrow());
            if (item.gap) {
                line.append(textSpan(`… ${item.gap} …`, "container-tag list-gap"));
                return;
            }
            const wrap = document.createElement("div");
            wrap.className = "list-node-wrap";
            const pointers = document.createElement("div");
            pointers.className = "list-pointers";
            if (item.pointers.length) pointers.append(textSpan(item.pointers.join(", "), "container-tag is-strong"), textSpan("↓", "container-tag"));
            const node = document.createElement("div");
            node.className = "list-node";
            ["added", "written", "reading"].forEach((mark) => {
                if ((view[mark] || []).includes(item.id)) node.classList.add(mark);
            });
            const last = position === row.items.length - 1;
            node.append(textSpan(item.text, ""), textSpan(last && row.end.kind === "none" ? "∅" : "•", ""));
            node.title = item.text;
            wrap.append(pointers, node);
            line.append(wrap);
            boxes[item.id] = node;
        });
        if (row.end.kind === "freed") line.append(listArrow(), pointerEnd("", true));
        if (row.end.kind === "more") line.append(listArrow(), textSpan("…", "container-tag list-gap"));
        if (row.end.kind === "joins") line.append(listArrow(), textSpan(`${row.end.text} (another row)`, "container-tag list-gap"));
        return {row, line, boxes};
    });
    elements.algorithmView.append(...rows.map(({line}) => line));
    // A pointer that is null now (`head = head->next` past the last node), `head ↓ ∅`, or whose
    // node the program has deleted.
    [...(view.nulls || []).map((name) => [name, false]), ...(view.freed || []).map((name) => [name, true])].forEach(([name, freed]) => {
        const line = document.createElement("div");
        line.className = "list-view";
        line.append(pointerEnd(name, freed));
        elements.algorithmView.append(line);
    });
    // A cycle: a line from the last node back under the row to the node it links to.
    rows.forEach(({row, line, boxes}) => {
        if (row.end.kind !== "cycle") return;
        const nodes = Object.values(boxes);
        const from = nodes[nodes.length - 1];
        const to = boxes[row.end.to];
        if (!from || !to) return;
        const back = document.createElement("div");
        back.className = "list-back";
        const left = to.offsetLeft + to.offsetWidth / 2;
        back.style.left = `${left}px`;
        back.style.width = `${Math.max(12, from.offsetLeft + from.offsetWidth - 11 - left)}px`;
        back.style.top = `${to.offsetTop + to.offsetHeight}px`;
        line.append(back);
    });
}

// Where a pointer (or, without a name, the row's last link) ends without a node.
function pointerEnd(name, freed) {
    const wrap = document.createElement("div");
    wrap.className = "list-node-wrap";
    const pointers = document.createElement("div");
    pointers.className = "list-pointers";
    if (name) pointers.append(textSpan(name, "container-tag is-strong"), textSpan("↓", "container-tag"));
    const box = document.createElement("div");
    box.className = freed ? "list-node is-freed" : "list-node is-null";
    if (freed) box.dataset.term = "已釋放";
    else box.title = `${name} is null`;
    box.append(textSpan(freed ? "已釋放" : "∅", ""));
    wrap.append(pointers, box);
    return wrap;
}

function listArrow() {
    const arrow = document.createElement("span");
    arrow.className = "list-arrow";
    arrow.setAttribute("aria-hidden", "true");
    return arrow;
}

function containerCell(view, entry) {
    const cell = textSpan(entry.text, "container-value");
    cell.title = entry.text;
    if ((view.added || []).includes(entry.index)) cell.classList.add("added");
    if ((view.reading || []).includes(entry.index)) cell.classList.add("reading");
    return cell;
}

function stackBody(view) {
    const body = document.createElement("div");
    body.className = "stack-view";
    const entries = view.entries || [];
    if (!entries.length) body.append(textSpan("empty", "container-tag"), textSpan("", ""));
    entries.forEach((entry, position) => {
        body.append(containerCell(view, entry), textSpan(position === 0 ? "← top" : "", "container-tag is-strong"));
    });
    const hidden = view.size - entries.length;
    if (hidden > 0) body.append(textSpan(`… ${hidden} more`, "container-tag"), textSpan("", ""));
    body.append(textSpan("bottom", "container-tag stack-bottom"), textSpan("", ""));
    return body;
}

function queueBody(view) {
    const entries = view.entries || [];
    // A jump in index between drawn entries is the folded middle of a long queue.
    const row = [];
    entries.forEach((entry, position) => {
        const gap = position ? entry.index - entries[position - 1].index - 1 : 0;
        if (gap > 0) row.push({gap});
        row.push({entry});
    });
    const body = document.createElement("div");
    body.className = "queue-view";
    body.style.setProperty("--queue-columns", String(Math.max(1, row.length)));
    body.append(textSpan("", ""));
    if (!row.length) body.append(textSpan("", ""));
    row.forEach((item, position) => {
        const label = !item.entry ? "" : position === 0 ? "front" : position === row.length - 1 ? "back" : "";
        body.append(textSpan(label, "container-tag is-strong"));
    });
    body.append(textSpan("", ""));
    body.append(textSpan("← pop", "container-tag queue-end"));
    if (!row.length) body.append(textSpan("empty", "container-tag"));
    row.forEach((item) => {
        body.append(item.gap ? textSpan(`… ${item.gap} …`, "container-tag") : containerCell(view, item.entry));
    });
    body.append(textSpan("← push", "container-tag queue-end"));
    return body;
}

// The user's choice of edge direction for graphs: "auto" follows the trace's guess.
function graphIsDirected(view) {
    if (state.graphDirection === "directed") return true;
    if (state.graphDirection === "undirected") return false;
    return Boolean(view.directed);
}

function graphDirectionPicker(view) {
    const picker = document.createElement("select");
    picker.className = "graph-direction-select";
    picker.setAttribute("aria-label", "Edge direction");
    picker.dataset.term = "Edge direction";
    picker.append(
        new Option(`auto (${view.directed ? "directed" : "undirected"})`, "auto"),
        new Option("directed", "directed"),
        new Option("undirected", "undirected"),
    );
    picker.value = state.graphDirection;
    picker.addEventListener("change", () => {
        state.graphDirection = picker.value;
        renderStep();
    });
    return picker;
}

function renderGraphAlgorithm(view) {
    if (!view.ready) {
        renderAlgorithmWaiting("Waiting for an adjacency structure to appear…");
        return;
    }
    const nodes = view.nodes || [];
    const frontier = view.frontier?.items || [];
    const labels = view.labels?.values || {};
    // The queue (or stack) is listed above the graph in order, and its vertices get a dashed ring.
    const meta = document.createElement("div");
    meta.className = "algorithm-meta graph-meta";
    const summary = document.createElement("span");
    summary.className = "graph-frontier";
    if (view.frontier && !view.container) {
        const entries = view.frontier.items;
        const front = entries.length ? entries.join("  ") : "empty";
        summary.textContent = `${view.frontier.name}: ${front}`;
    } else {
        summary.textContent = `${view.name || "graph"}, ${nodes.length} vertices`;
    }
    // Whether each edge was stored one way (arrows) or both ways is guessed from the whole
    // trace; a symmetric directed graph looks undirected, so the user can override the guess.
    const directed = graphIsDirected(view);
    const edges = directed || !view.undirected ? view.edges || [] : view.undirected.map((position) => view.edges[position]);
    if (view.directed !== undefined) {
        summary.append(graphDirectionPicker(view));
    }
    const legend = [["active", "Current"], ["visited", "Visited"]];
    if (view.checking) legend.push(["checking", "Edge being checked"]);
    // Per-vertex entries the highlighted line reads (`dis[n]`): ringed, and printed with their value.
    const reading = new Set((view.reading || []).map((entry) => entry.vertex));
    if (reading.size) legend.push(["reading", "Reading"]);
    // An answer path being built (`route`): its vertices and the edges between them, in order.
    const routeNodes = view.route ? [...view.route.items, ...(view.route.next ? [view.route.next] : [])] : [];
    const routeVertices = new Set(routeNodes);
    const routeEdges = new Set(routeNodes.slice(1).map((node, index) => [routeNodes[index], node].sort().join("|")));
    if (routeNodes.length) legend.push(["route", "Route"]);
    if (view.frontier) legend.push(["frontier", `In ${view.frontier.name}`]);
    meta.append(summary, algorithmLegend(legend));
    const readoutTexts = (other) => [
        ...(other.route ? [`${other.route.name}: ${other.route.items.join(" ")}`] : []),
        ...(other.reading || []).map((entry) => entry.text),
    ];
    elements.algorithmView.append(meta);
    steadyReadouts(meta, "readouts", readoutTexts(view), readoutTexts);
    // The viewBox matches the panel, so the graph fills it and nodes can be dragged to its edges.
    const area = algorithmViewArea(meta);
    const width = Math.max(320, Math.floor(area.width));
    const height = Math.max(160, Math.floor(area.height));
    const nodeRadius = 26;
    const centerX = width / 2;
    const centerY = height / 2;
    // An ellipse uses a wide panel better than a circle; 60px on each side leaves room for value labels.
    const radiusY = Math.max(40, height / 2 - nodeRadius - 16);
    const radiusX = Math.max(40, Math.min(width / 2 - nodeRadius - 60, radiusY * 2.2));
    const clampX = (x) => Math.min(Math.max(nodeRadius + 2, x), width - nodeRadius - 2);
    const clampY = (y) => Math.min(Math.max(nodeRadius + 2, y), height - nodeRadius - 2);
    const positions = new Map();
    // A tree gets parent links from the backend.
    const parentLinks = Object.entries(view.parents || {}).map(([child, parent]) => ({source: child, target: parent}));
    const treePositions = parentLinks.length ? layoutForest(nodes, parentLinks, width, height, nodeRadius) : new Map();
    nodes.forEach((node, index) => {
        const nodeId = String(node);
        const saved = state.algorithmGraphPositions.get(`${view.name || "graph"}:${nodeId}`);
        const angle = (Math.PI * 2 * index) / Math.max(1, nodes.length) - Math.PI / 2;
        const position = saved || treePositions.get(nodeId) || {
            x: centerX + Math.cos(angle) * radiusX,
            y: centerY + Math.sin(angle) * radiusY,
        };
        positions.set(nodeId, {x: clampX(position.x), y: clampY(position.y)});
    });
    const visited = new Set((view.visited || []).map(String));
    const queued = new Set(frontier.map(String));
    const svg = svgElement("svg", {class: "algorithm-graph-svg", viewBox: `0 0 ${width} ${height}`, width, height});
    if (directed) {
        const defs = svgElement("defs");
        const marker = svgElement("marker", {
            id: "graph-arrow", viewBox: "0 0 10 10", refX: "10", refY: "5",
            markerWidth: "7", markerHeight: "7", orient: "auto-start-reverse",
        });
        marker.append(svgElement("path", {class: "algorithm-graph-arrow", d: "M 0 0 L 10 5 L 0 10 z"}));
        defs.append(marker);
        svg.append(defs);
    }
    // Edges joining the same two vertices (a parallel edge, or a→b beside b→a) bend apart, so
    // each one stays visible; a lone edge is straight.
    const pairKey = (edge) => [String(edge.source), String(edge.target)].sort().join("|");
    const pairSizes = new Map();
    edges.forEach((edge) => pairSizes.set(pairKey(edge), (pairSizes.get(pairKey(edge)) || 0) + 1));
    const pairSeen = new Map();
    const edgeBend = (edge) => {
        const key = pairKey(edge);
        const position = pairSeen.get(key) || 0;
        pairSeen.set(key, position + 1);
        return (position - (pairSizes.get(key) - 1) / 2) * 28;
    };
    // The curve through a control point pushed `bend` px off the middle of the edge, measured
    // on the side fixed by the vertex order, so a→b and b→a bend to opposite sides.
    const edgeCurve = (edge, source, target, bend) => {
        const flip = String(edge.source) <= String(edge.target) ? 1 : -1;
        const dx = target.x - source.x;
        const dy = target.y - source.y;
        const length = Math.hypot(dx, dy) || 1;
        const normal = {x: (-dy / length) * flip, y: (dx / length) * flip};
        const control = {
            x: (source.x + target.x) / 2 + normal.x * bend * 2,
            y: (source.y + target.y) / 2 + normal.y * bend * 2,
        };
        return {control};
    };
    // Directed edges stop at the target's rim so the arrowhead stays visible.
    const placeEdge = (path, edge, source, target, bend) => {
        const {control} = edgeCurve(edge, source, target, bend);
        const dx = target.x - control.x;
        const dy = target.y - control.y;
        const length = Math.hypot(dx, dy) || 1;
        const inset = directed ? nodeRadius + 3 : 0;
        const end = {x: target.x - (dx / length) * inset, y: target.y - (dy / length) * inset};
        path.setAttribute("d", `M ${source.x} ${source.y} Q ${control.x} ${control.y} ${end.x} ${end.y}`);
    };
    const edgeElements = [];
    // The checked edge is one edge, matched by direction when drawn directed.
    let checkedDrawn = false;
    const isChecked = (edge) => {
        const check = view.checking;
        if (!check || checkedDrawn) return false;
        return directed
            ? String(edge.source) === String(check.source) && String(edge.target) === String(check.target)
            : pairKey(edge) === pairKey(check);
    };
    edges.forEach((edge) => {
        const source = positions.get(String(edge.source));
        const target = positions.get(String(edge.target));
        if (!source || !target) return;
        const bend = edgeBend(edge);
        const line = svgElement("path", {class: "algorithm-graph-edge"});
        // The edge from the current vertex to the neighbour the code is looking at.
        if (isChecked(edge)) {
            line.classList.add("checking");
            checkedDrawn = true;
        }
        if (routeEdges.has(pairKey(edge))) line.classList.add("on-route");
        if (directed) line.setAttribute("marker-end", "url(#graph-arrow)");
        placeEdge(line, edge, source, target, bend);
        svg.append(line);
        edgeElements.push({edge, line, bend});
    });
    const nodeElements = new Map();
    nodes.forEach((node) => {
        const nodeId = String(node);
        const position = positions.get(nodeId);
        const classes = ["algorithm-graph-node"];
        if (visited.has(String(node))) classes.push("visited");
        if (String(view.current) === String(node)) classes.push("current");
        if (queued.has(nodeId)) classes.push("queued");
        if (reading.has(nodeId)) classes.push("reading");
        if (routeVertices.has(nodeId)) classes.push("on-route");
        const group = svgElement("g", {class: classes.join(" "), transform: `translate(${position.x} ${position.y})`});
        if (queued.has(nodeId)) group.append(svgElement("circle", {class: "queue-ring", r: String(nodeRadius + 5)}));
        if (reading.has(nodeId)) group.append(svgElement("circle", {class: "reading-ring", r: String(nodeRadius + 9)}));
        group.append(svgElement("circle", {r: String(nodeRadius)}));
        const label = svgElement("text");
        label.textContent = String(node);
        group.append(label);
        if (Object.hasOwn(labels, nodeId)) {
            // A per-vertex value such as dis[v], written beside the vertex.
            const value = svgElement("text", {class: "node-value", x: String(nodeRadius + 6), y: String(-nodeRadius + 6)});
            value.textContent = `${view.labels.name}=${labels[nodeId]}`;
            group.append(value);
        }
        svg.append(group);
        nodeElements.set(nodeId, group);
    });
    const updateEdges = () => {
        edgeElements.forEach(({edge, line, bend}) => {
            const source = positions.get(String(edge.source));
            const target = positions.get(String(edge.target));
            if (!source || !target) return;
            placeEdge(line, edge, source, target, bend);
        });
    };
    enableSvgNodeDragging({
        svg,
        nodeElements,
        positions,
        updateEdges,
        positionStore: {
            set(nodeId, position) {
                state.algorithmGraphPositions.set(`${view.name || "graph"}:${nodeId}`, position);
            },
        },
        nodeWidth: nodeRadius * 2,
        nodeHeight: nodeRadius * 2,
        centered: true,
    });
    elements.algorithmView.append(svg);
}

// Parent-pointer forest: roots on the top row, each subtree centred over its children.
function layoutForest(nodes, edges, width, height, nodeRadius) {
    const parentOf = new Map(edges.map((edge) => [String(edge.source), String(edge.target)]));
    const children = new Map(nodes.map((node) => [String(node), []]));
    parentOf.forEach((parent, child) => children.get(parent)?.push(child));
    const roots = nodes.map(String).filter((node) => !parentOf.has(node) || !children.has(parentOf.get(node)));
    const depth = new Map();
    const slots = new Map();
    let nextSlot = 0;
    const place = (node, level) => {
        if (depth.has(node)) return;
        depth.set(node, level);
        const kids = children.get(node) || [];
        kids.forEach((child) => place(child, level + 1));
        const placed = kids.filter((child) => slots.has(child));
        slots.set(node, placed.length
            ? (slots.get(placed[0]) + slots.get(placed[placed.length - 1])) / 2
            : nextSlot++);
    };
    roots.forEach((root) => place(root, 0));
    // Cycles cannot occur in a valid parent array, but never leave a vertex unplaced.
    nodes.map(String).forEach((node) => place(node, 0));
    const levels = Math.max(1, ...depth.values()) + 1;
    const gapX = Math.max(nodeRadius * 2 + 12, (width - nodeRadius * 2) / Math.max(1, nextSlot));
    const gapY = Math.min(110, (height - nodeRadius * 2 - 16) / Math.max(1, levels - 1));
    const left = (width - gapX * (nextSlot - 1)) / 2;
    const positions = new Map();
    slots.forEach((slot, node) => {
        positions.set(node, {x: left + slot * gapX, y: nodeRadius + 10 + depth.get(node) * gapY});
    });
    return positions;
}

const RECURSION_NODE = {height: 46, gapX: 18, gapY: 36, padding: 18, charWidth: 7.9};

// Lay out every call once per trace so nodes keep their place as the tree grows step by step.
function layoutRecursionTree(nodes) {
    const children = new Map();
    const roots = [];
    nodes.forEach((node) => {
        if (node.parent === null || node.parent === undefined) roots.push(node);
        else children.set(node.parent, [...(children.get(node.parent) || []), node]);
    });
    // `✕ ZeroDivisionError` is the point of such a node, so it sets the width too.
    const longest = Math.max(...nodes.map((node) => Math.max(recursionNodeText(node).length, node.exception ? node.exception.length + 2 : 0)));
    const width = Math.max(90, Math.min(300, Math.round(longest * RECURSION_NODE.charWidth + 24)));
    const positions = new Map();
    let leaves = 0;
    let maxDepth = 0;
    const place = (node, depth) => {
        maxDepth = Math.max(maxDepth, depth);
        const kids = children.get(node.id) || [];
        let x;
        if (!kids.length) {
            x = leaves * (width + RECURSION_NODE.gapX);
            leaves += 1;
        } else {
            kids.forEach((kid) => place(kid, depth + 1));
            x = (positions.get(kids[0].id).x + positions.get(kids[kids.length - 1].id).x) / 2;
        }
        positions.set(node.id, {x, y: depth * (RECURSION_NODE.height + RECURSION_NODE.gapY)});
    };
    roots.forEach((root) => place(root, 0));
    return {
        positions,
        nodeWidth: width,
        width: Math.max(width, leaves * (width + RECURSION_NODE.gapX) - RECURSION_NODE.gapX),
        height: (maxDepth + 1) * (RECURSION_NODE.height + RECURSION_NODE.gapY) - RECURSION_NODE.gapY,
    };
}

function recursionNodeText(node) {
    return node.order ? `#${node.order} ${node.label}` : node.label;
}

const SEGMENT_NODE = {height: 42, gapX: 10, levelGap: 34, padding: 16, charWidth: 8.4, baseHeight: 30};


function renderRecursionTreeAlgorithm(view) {
    const tree = state.result?.algorithm?.recursion_tree;
    const step = view.at_step ?? state.currentStep;
    const nodes = (tree?.nodes || []);
    const visible = nodes.filter((node) => node.start_step <= step);
    if (!visible.length) {
        renderAlgorithmWaiting("Waiting for the first function call…");
        return;
    }
    if (!tree.layout) tree.layout = layoutRecursionTree(nodes);
    const {nodeWidth, width, height} = tree.layout;
    const nodeHeight = RECURSION_NODE.height;
    const onStack = new Set();
    for (let id = view.current; id !== null && id !== undefined; id = nodes[id].parent) onStack.add(id);

    const meta = document.createElement("div");
    meta.className = "algorithm-meta is-sticky";
    const summary = document.createElement("span");
    summary.textContent = `${visible.length} of ${nodes.length} calls${tree.truncated ? ", first 400 shown" : ""}`;
    meta.append(summary, algorithmLegend([
        ["active", "Running now"],
        ["on-stack", "Waiting on a call"],
        ["returned", "Returned"],
        ...(nodes.some((node) => node.exception) ? [["failed", "Exception"]] : []),
    ]));
    // Pinned to the visible width, so the legend stays in view while the tree scrolls.
    meta.style.width = `${Math.max(0, algorithmViewArea().width)}px`;
    elements.algorithmView.append(meta);

    // Shrink large trees a little to fit, but keep labels readable; past 85% the panel scrolls.
    // The drawing surface is at least the panel's size, so nodes can be dragged anywhere in it.
    const minimumScale = 0.85;
    const area = algorithmViewArea(meta);
    const pad = RECURSION_NODE.padding;
    const contentWidth = width + pad * 2;
    const contentHeight = height + pad * 2;
    const scale = Math.max(minimumScale, Math.min(1, area.width / contentWidth, area.height / contentHeight));
    const surfaceWidth = Math.max(contentWidth, Math.floor(area.width / scale));
    const surfaceHeight = Math.max(contentHeight, Math.floor(area.height / scale));
    const offset = {x: pad + (surfaceWidth - contentWidth) / 2, y: pad};
    const svg = svgElement("svg", {
        class: "recursion-tree-svg",
        viewBox: `0 0 ${surfaceWidth} ${surfaceHeight}`,
        width: Math.round(surfaceWidth * scale),
        height: Math.round(surfaceHeight * scale),
    });

    // Dragged positions are stored relative to the layout, so they survive panel resizes.
    const positions = new Map();
    visible.forEach((node) => {
        const base = state.recursionPositions.get(node.id) || tree.layout.positions.get(node.id);
        positions.set(node.id, {x: base.x + offset.x, y: base.y + offset.y});
    });

    const visibleIds = new Set(visible.map((node) => node.id));
    const edges = visible
        .filter((node) => visibleIds.has(node.parent))
        .map((node) => {
            const path = svgElement("path", {class: `recursion-edge${onStack.has(node.id) ? " on-stack" : ""}`});
            svg.append(path);
            return {node, path};
        });
    const updateEdges = () => {
        edges.forEach(({node, path}) => {
            const from = positions.get(node.parent);
            const to = positions.get(node.id);
            const startX = from.x + nodeWidth / 2;
            const startY = from.y + nodeHeight;
            const endX = to.x + nodeWidth / 2;
            const middleY = (startY + to.y) / 2;
            path.setAttribute("d", `M ${startX} ${startY} C ${startX} ${middleY}, ${endX} ${middleY}, ${endX} ${to.y}`);
        });
    };

    const maxChars = Math.floor((nodeWidth - 16) / RECURSION_NODE.charWidth);
    const nodeElements = new Map();
    visible.forEach((node) => {
        const position = positions.get(node.id);
        const returned = node.end_step !== null && node.end_step < step;
        const classes = ["recursion-node"];
        if (node.id === view.current) classes.push("current");
        else if (onStack.has(node.id)) classes.push("on-stack");
        else if (returned) classes.push(node.exception ? "failed" : "returned");
        const ending = returned && (node.exception ? `✕ ${node.exception}` : node.return_value !== null && `→ ${node.return_value}`);
        const group = svgElement("g", {class: classes.join(" "), transform: `translate(${position.x} ${position.y})`});
        group.append(svgElement("rect", {width: nodeWidth, height: nodeHeight, rx: 4}));
        const label = svgElement("text", {class: "recursion-label", x: 10, y: ending ? 18 : 27});
        if (node.order) {
            const order = svgElement("tspan", {class: "recursion-order"});
            order.textContent = `#${node.order} `;
            label.append(order);
        }
        label.append(truncate(node.label, maxChars - (node.order ? String(node.order).length + 2 : 0)));
        group.append(label);
        if (ending) {
            const result = svgElement("text", {class: "recursion-return", x: 10, y: 36});
            result.textContent = truncate(ending, maxChars);
            group.append(result);
        }
        const title = svgElement("title");
        title.textContent = node.order ? `Call #${node.order}: ${node.title || node.label}` : (node.title || node.label);
        group.append(title);
        svg.append(group);
        nodeElements.set(node.id, group);
    });
    updateEdges();
    enableSvgNodeDragging({
        svg,
        nodeElements,
        positions,
        updateEdges,
        positionStore: {
            set(nodeId, position) {
                state.recursionPositions.set(nodeId, {x: position.x - offset.x, y: position.y - offset.y});
            },
        },
        nodeWidth,
        nodeHeight,
        centered: false,
    });

    const wrapper = document.createElement("div");
    wrapper.className = "recursion-tree";
    wrapper.append(svg);
    elements.algorithmView.append(wrapper);

    // Keep the running call in view when the tree is larger than the panel.
    const current = positions.get(view.current);
    if (current && (scale === minimumScale || state.viewZoom > 1)) {
        elements.algorithmView.scrollLeft = current.x * scale * state.viewZoom - area.width / 2;
        elements.algorithmView.scrollTop = current.y * scale * state.viewZoom - area.height / 2;
    }
}

const CALL_CHAIN_NODE = {height: 44, gapX: 44, gapY: 36, padding: 16, charWidth: 8.4};

function renderCallTreeAlgorithm(view) {
    const frames = view.frames || [];
    if (!frames.length) {
        renderAlgorithmWaiting("Waiting for a function call…");
        return;
    }
    // Boxes are keyed by stack depth, so a box keeps its dragged place while that frame lives.
    const hidden = view.hidden || 0;
    const items = frames.map((frame, index) => ({
        key: `depth-${index === 0 ? 0 : index + hidden}`,
        label: `${frame.function}() · line ${frame.line}`,
        current: index === frames.length - 1,
    }));
    if (hidden) items.splice(1, 0, {key: "hidden", label: `… ${hidden} more calls`, current: false, hidden: true});

    const area = algorithmViewArea();
    const pad = CALL_CHAIN_NODE.padding;
    const longest = Math.max(...items.map((item) => item.label.length));
    const nodeWidth = Math.max(150, Math.round(longest * CALL_CHAIN_NODE.charWidth + 28));
    const nodeHeight = CALL_CHAIN_NODE.height;
    const perRow = Math.max(1, Math.floor((area.width - pad * 2 + CALL_CHAIN_NODE.gapX) / (nodeWidth + CALL_CHAIN_NODE.gapX)));
    const rows = Math.ceil(items.length / perRow);
    const contentWidth = (rows > 1 ? perRow : items.length) * (nodeWidth + CALL_CHAIN_NODE.gapX) - CALL_CHAIN_NODE.gapX;
    const contentHeight = rows * (nodeHeight + CALL_CHAIN_NODE.gapY) - CALL_CHAIN_NODE.gapY;
    const width = Math.max(Math.floor(area.width), contentWidth + pad * 2);
    const height = Math.max(Math.floor(area.height), contentHeight + pad * 2);
    const origin = {x: (width - contentWidth) / 2, y: Math.max(pad, (height - contentHeight) / 2)};

    // Rows run left-to-right, then right-to-left, so each arrow joins neighbours and a new row
    // starts directly below the end of the previous one.
    const positions = new Map();
    items.forEach((item, index) => {
        const saved = state.callChainPositions.get(item.key);
        const row = Math.floor(index / perRow);
        const column = row % 2 === 0 ? index % perRow : perRow - 1 - (index % perRow);
        const x = origin.x + column * (nodeWidth + CALL_CHAIN_NODE.gapX);
        const y = origin.y + Math.floor(index / perRow) * (nodeHeight + CALL_CHAIN_NODE.gapY);
        positions.set(item.key, saved
            ? {x: Math.min(Math.max(4, saved.x), width - nodeWidth - 4), y: Math.min(Math.max(4, saved.y), height - nodeHeight - 4)}
            : {x, y});
    });

    const svg = svgElement("svg", {class: "call-chain-svg", viewBox: `0 0 ${width} ${height}`, width, height});
    const defs = svgElement("defs");
    const marker = svgElement("marker", {id: "call-chain-arrow", viewBox: "0 0 10 10", refX: "9", refY: "5", markerWidth: "7", markerHeight: "7", orient: "auto-start-reverse"});
    marker.append(svgElement("path", {class: "call-chain-arrow-head", d: "M 0 0 L 10 5 L 0 10 z"}));
    defs.append(marker);
    svg.append(defs);

    const links = items.slice(1).map((item, index) => {
        const path = svgElement("path", {class: "call-chain-edge", "marker-end": "url(#call-chain-arrow)"});
        svg.append(path);
        return {from: items[index].key, to: item.key, path};
    });
    // Arrows leave the side of a box that faces the next one, so they stay readable after dragging.
    const updateEdges = () => {
        links.forEach(({from, to, path}) => {
            const a = positions.get(from);
            const b = positions.get(to);
            const ax = a.x + nodeWidth / 2;
            const ay = a.y + nodeHeight / 2;
            const bx = b.x + nodeWidth / 2;
            const by = b.y + nodeHeight / 2;
            let start;
            let end;
            if (Math.abs(bx - ax) * nodeHeight >= Math.abs(by - ay) * nodeWidth) {
                const direction = Math.sign(bx - ax) || 1;
                start = {x: ax + direction * nodeWidth / 2, y: ay};
                end = {x: bx - direction * nodeWidth / 2, y: by};
                const bend = Math.max(20, Math.abs(end.x - start.x) / 2) * direction;
                path.setAttribute("d", `M ${start.x} ${start.y} C ${start.x + bend} ${start.y}, ${end.x - bend} ${end.y}, ${end.x} ${end.y}`);
            } else {
                const direction = Math.sign(by - ay) || 1;
                start = {x: ax, y: ay + direction * nodeHeight / 2};
                end = {x: bx, y: by - direction * nodeHeight / 2};
                const bend = Math.max(16, Math.abs(end.y - start.y) / 2) * direction;
                path.setAttribute("d", `M ${start.x} ${start.y} C ${start.x} ${start.y + bend}, ${end.x} ${end.y - bend}, ${end.x} ${end.y}`);
            }
        });
    };

    const nodeElements = new Map();
    items.forEach((item) => {
        const position = positions.get(item.key);
        const classes = ["call-chain-node"];
        if (item.current) classes.push("current");
        if (item.hidden) classes.push("hidden-frames");
        const group = svgElement("g", {class: classes.join(" "), transform: `translate(${position.x} ${position.y})`});
        group.append(svgElement("rect", {width: nodeWidth, height: nodeHeight, rx: 4}));
        const label = svgElement("text", {x: nodeWidth / 2, y: nodeHeight / 2});
        label.textContent = item.label;
        group.append(label);
        svg.append(group);
        nodeElements.set(item.key, group);
    });
    updateEdges();
    enableSvgNodeDragging({
        svg,
        nodeElements,
        positions,
        updateEdges,
        positionStore: state.callChainPositions,
        nodeWidth,
        nodeHeight,
        centered: false,
    });
    elements.algorithmView.append(svg);
}

function renderExecutionAlgorithm(view) {
    const wrapper = document.createElement("div");
    wrapper.className = "execution-visualizer";
    const orbit = document.createElement("div");
    orbit.className = "execution-orbit";
    orbit.textContent = `${view.function || "<module>"}()\nline ${view.line ?? "—"}\n${view.event || "execution"}`;
    orbit.style.whiteSpace = "pre-line";
    wrapper.append(orbit);
    elements.algorithmView.append(wrapper);
}

function renderEmptyTrace() {
    renderSource(0);
    elements.location.textContent = "Finished";
    elements.stepLabel.textContent = "No trace events";
    elements.eventLabel.textContent = "—";
    elements.variables.replaceChildren();
    elements.variables.hidden = true;
    renderOutput("");
    elements.algorithmView.replaceChildren();
    elements.algorithmView.className = "algorithm-canvas";
    renderAlgorithmWaiting("This program produced no visualization steps.");
}
