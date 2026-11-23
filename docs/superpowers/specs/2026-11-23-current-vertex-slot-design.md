# 「現在走到哪個點？」選擇格

## 為什麼
DFS 的 Current 節點是用變數名字猜的（`u/node/cur…`），參數叫 `x` 就沒標。使用者不想再被猜錯：要自己指定哪個變數是現在的點。

## 目標
- BFS、DFS、Shortest path 的選擇卡各加一格「現在走到哪個點？」（slot `current`，可選「不用」）。
- 選了之後，圖的 Current 只看這個變數；選「不用」就不標 Current。
- 預先填好，大多數時候直接按 Run。

## 不做
- 迷宮（格子圖）不用這一格：目前格子已由程式裡的 `a[r][c]` 決定。
- 不改「正在檢查的邊」（`checking`）的找法。
- 沒選演算法（Other）時維持原本的猜法（名字清單 + `v[x]` 迴圈）。

## 做法（使用者選 A：Run 前的選擇卡）
另一個做法 B（Run 之後在 View 旁邊選）沒選：同一件事會分成兩個地方選，而且一樣要重跑。

### 後端
- `chooser.py`：`CHOICES` 的 bfs / dfs / shortest_path 加 `current`；加進 `OPTIONAL_SLOTS`；`SLOTS` 加 `current`。
- 候選：程式裡的整數單值變數，包含函式參數和迴圈變數（C++ 從 `declared_types`，Python 從賦值、`def` 參數、`for` 目標）。
- `likely`：鄰居迴圈裡的點（`analyzer._neighbour_loops`：`for (int i : v[x])` → `x`），再來是名字 `u/node/current/vertex/now/cur`。
- `analyzer._choice_plan` 把 `current` 放進 picks；`_graph_visualization` 有 picks 時 Current 只用 `picks["current"]`（空字串 = 不標），不再猜名字。

### 前端
- `CHOICE_SLOTS` 的 bfs / dfs / shortest_path 加 `{slot: "current", question: "現在走到哪個點？", hint: "這個點會塗黃", optional: true}`，放在「圖存在哪？」下面。
- 圖選的是字元地圖（shape `rows`）時隱藏這一格。沒有 `likely` 時預設「不用」，但這一格仍然顯示，讓使用者可以自己選。

## 留給實作者決定
- 候選清單排序的細節、測試怎麼寫。
- 外觀沿用現有的格子樣式，不另外做 mockup；做完截圖確認。
