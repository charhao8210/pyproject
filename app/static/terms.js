// Every word the debugger shows, and what it means. The main page shows these on hover
// (`data-term="Visited"`); the help page (/help) lists them all. One list for both.
(function () {
    const TERMS = [
        // Visualizer marks
        {group: "視覺化圖的標記", term: "Visited", tip: "已經走過的格子或節點：visited / vis 陣列為 true，或距離表已經有值（-1、INF 代表還沒走到）。牆壁永遠不算。"},
        {group: "視覺化圖的標記", term: "Frontier", tip: "還在 queue 或 stack 裡、等著被處理的格子。"},
        {group: "視覺化圖的標記", term: "Current", tip: "程式現在所在的格子或節點，例如 node、u、row/col 指到的位置。"},
        {group: "視覺化圖的標記", term: "Reading", tip: "這一行讀取的格子（黃色），例如 if a[j] > a[j + 1] 會標第 j 和 j + 1 格；只寫入的 a[j] = 0 不算。格子下方的 i、j、mid 是索引變數指到的位置，只標在程式真的用它索引的陣列上。"},
        {group: "視覺化圖的標記", term: "Changed", tip: "這一行執行後值改變的格子（橘框）。只比較前後兩步的值：寫入一樣的值不會標，erase 讓後面的元素往前移則會標。"},
        {group: "視覺化圖的標記", term: "Merged", tip: "merge sort 合併時，左右兩半已經放進合併結果（例如 result）的元素，畫成淡色：索引 i、j 左邊的格子。圖例寫成「已放進 result」。"},
        {group: "視覺化圖的標記", term: "Pivot", tip: "快速排序的基準值：比它小的放左邊、比它大的放右邊，兩邊再各自排序。"},
        {group: "視覺化圖的標記", term: "New", tip: "這一行新加進容器的元素（push、push_back、append），只在這一步標成淺藍色，下一步恢復一般顏色。"},
        {group: "視覺化圖的標記", term: "Linked list", tip: "鏈結串列：有 next 欄位（Python 也認得 nxt、link、next_node）的物件（例如 Node）畫成「值 | •」的方塊，箭頭指向 next。上方的名字是指到這個節點的變數（head、cur），∅ 代表 next 是 None（C++ 是 nullptr）；名字下面直接接一個 ∅ 方塊，代表這個指標現在是 None / nullptr（例如 head 走過最後一個節點）；從最後一個節點繞回前面的線代表有環。很長的串列只畫前 6 個和後 2 個，中間寫「… N …」，但被變數指到的節點一定畫出來。"},
        {group: "視覺化圖的標記", term: "已釋放", tip: "C++ 的節點已經被 delete（或 free），但這個指標或 next 還指著原來的位置。再用它讀寫資料就是錯誤（dangling pointer）。"},
        {group: "視覺化圖的標記", term: "Blocked", tip: "牆壁（# 或 *），不能走。"},
        {group: "視覺化圖的標記", term: "In queue", tip: "現在在 queue、stack 或 priority_queue 裡的節點（虛線外圈）。圖的左邊或上方會依序列出整個佇列，第一個最先被取出。"},
        {group: "視覺化圖的標記", term: "Route", tip: "程式正在組出的答案路徑（例如 route、path 陣列），用藍色粗線依序連起來；回溯時連到目前的 now。"},
        {group: "視覺化圖的標記", term: "Edge being checked", tip: "目前節點正在檢查的那條邊（黃色粗線）。"},
        {group: "視覺化圖的標記", term: "directed", tip: "有向圖：每條邊只存了一個方向（例如只有 adj[a].push_back(b)），所以畫箭頭。兩點之間有多條邊時會畫成分開的弧線。"},
        {group: "視覺化圖的標記", term: "undirected", tip: "無向圖：每條邊兩個方向都存了（adj[a] 和 adj[b] 都有），所以每條邊只畫一次、不畫箭頭。"},
        {group: "視覺化圖的標記", term: "Edge direction", tip: "邊的方向是從資料猜的：每條邊兩個方向都存了就當成無向圖。但有向圖也可能剛好兩個方向都有（1→2 和 2→1），猜錯時在這裡改成 directed 或 undirected。"},
        {group: "視覺化圖的標記", term: "∞", tip: "INF（例如 1e9、0x3f3f3f3f）這種「還沒算出來」的佔位值。畫成虛線短柱，不參與長條高度的縮放；滑鼠停在上面可看實際數字。"},
        {group: "視覺化圖的標記", term: "off the grid", tip: "這組座標在格子外面（例如往牆外試探的 nr = -1），所以圖上沒有標記。"},
        {group: "視覺化圖的標記", term: "clipped", tip: "資料太大，只畫出前面一部分。長陣列只讀取前 50 項，標題會寫「0–49 of 80 items」。"},
        {group: "視覺化圖的標記", term: "last known state", tip: "這個變數現在不在範圍內（例如在別的函式裡），圖上顯示的是它最後一次看得到的樣子。"},
        {group: "視覺化圖的標記", term: "sorting…", tip: "a.sort(key=…) 正在執行 key 函式。Python 排序時會暫時清空這個 list，所以圖上先顯示排序前的樣子；排完那一步會把值改變的位置標成 Changed。"},
        {group: "視覺化圖的標記", term: "Running now", tip: "正在執行的那一次函式呼叫。"},
        {group: "視覺化圖的標記", term: "Waiting on a call", tip: "還沒結束、正在等子呼叫回傳的呼叫。"},
        {group: "視覺化圖的標記", term: "Returned", tip: "已經結束的呼叫；箭頭後面是它回傳的值。"},
        {group: "視覺化圖的標記", term: "Exception", tip: "因為例外（例如 ZeroDivisionError）而中斷的呼叫，沒有回傳值；✕ 後面是例外的名稱。只有 Python 會標。"},
        // The variables beside the view
        {group: "變數卡片", term: "same list as", tip: "↪ 後面是這個變數指向的物件：same list as a 代表和 a 是同一個 list（例如 b = a）；matrix[1] 代表它就是 matrix 的第 1 列（例如 row = matrix[1]）。改其中一個，另一個也會跟著變。滑鼠停在上面時，會把那個位置在圖上和變數卡片裡框起來。"},
        {group: "變數卡片", term: "integer", tip: "斜體的 integer / floating / text：找不到這個變數的宣告，所以只顯示值的種類，不猜它是 int 還是 long long。"},
        {group: "變數卡片", term: "Function", tip: "「單一值」卡片右上角的名字：現在所在的函式。lambda 會顯示存放它的變數名稱（例如 dfs）。"},
        // Algorithm chooser before Run
        {group: "選擇演算法（Run 之前）", term: "Array simulation", tip: "陣列模擬：把選的陣列畫成長條圖，看它每一格怎麼變。字元陣列（vector<string>、char a[N][M]）畫成一字一格、旁邊標 index 的格子，# 只是一般字元；一個字串畫成一排字元。"},
        {group: "選擇演算法（Run 之前）", term: "Sorting", tip: "排序：把選的陣列畫成長條圖，看比較與交換。"},
        {group: "選擇演算法（Run 之前）", term: "Stack", tip: "堆疊：直立畫出選的容器，top 在最上面；只畫最上面 10 個。"},
        {group: "選擇演算法（Run 之前）", term: "Queue", tip: "佇列：橫著畫出選的容器，左邊 front 先出、右邊 back 進。"},
        {group: "選擇演算法（Run 之前）", term: "Linked List", tip: "鏈結串列：從選的節點指標（例如 head）開始，沿著 next 畫出方塊和箭頭。"},
        {group: "選擇演算法（Run 之前）", term: "BFS", tip: "廣度優先搜尋：畫選的圖或迷宮，左邊畫選的 queue，可以在標題列切換成上方。"},
        {group: "選擇演算法（Run 之前）", term: "DFS", tip: "深度優先搜尋：畫選的圖或迷宮，左邊畫選的 stack，可以在標題列切換成上方；用遞迴寫的沒有 stack，選「不用」。"},
        {group: "選擇演算法（Run 之前）", term: "Recursion", tip: "遞迴：畫遞迴樹，每個節點是一次呼叫和它的參數、回傳值。"},
        {group: "選擇演算法（Run 之前）", term: "Other", tip: "以上都不是：讓程式自己猜要怎麼畫，可能畫得不好。"},
        {group: "選擇演算法（Run 之前）", term: "picked before Run", tip: "圖是照你在 Run 之前選的演算法和變數畫的，不是猜的。要換就按 Edit code 回到選擇卡片。"},
        // Header and timeline
        {group: "上方與時間軸", term: "guessed from the code", tip: "選 Other 時，演算法名稱是從程式碼的樣子猜的，可能猜錯。猜錯時按 Edit code 選一個演算法，或用 View 選單換一種畫法。"},
        {group: "上方與時間軸", term: "View", tip: "選擇要怎麼畫：第一項是你在 Run 之前選的演算法（選 Other 時是 Auto，自動選的畫法），其他選項可以暫時指定要畫哪個變數、用哪種圖。"},
        {group: "上方與時間軸", term: "Input values", tip: "圖上方的 n = 5 這一列：只讀一次、之後不會再變的輸入值。讀進來的那一步會先用淺藍色標出。"},
        {group: "上方與時間軸", term: "line", tip: "事件 line：停在一般的一行程式，黃色那行還沒執行。"},
        {group: "上方與時間軸", term: "call", tip: "事件 call：剛進入一個函式。"},
        {group: "上方與時間軸", term: "return", tip: "事件 return：函式要回傳了。"},
        {group: "上方與時間軸", term: "exception", tip: "事件 exception（RE，執行錯誤）：程式在這裡出錯停止，例如除以零、陣列越界、assert 失敗。"},
        {group: "上方與時間軸", term: "stopped", tip: "事件 stopped：程式被停下來，前面的步驟都還在（最多顯示 5000 步）。超過時間限制（Python 10 秒、C++ 30 秒，包含記錄每一步的時間）是 TLE；C++ 超過 5000 步也會停，但只代表步數太多，不一定會 TLE。"},
        {group: "上方與時間軸", term: "Loop jump", tip: "|‹ 回到這個迴圈開始之前，›| 跳到這個迴圈結束之後；不在迴圈裡時不能按。"},
    ];

    const byTerm = new Map(TERMS.map((entry) => [entry.term, entry.tip]));

    // `In q`, `In pq`, `In stack`: the queue's own name follows "In".
    function lookup(term) {
        if (byTerm.has(term)) return byTerm.get(term);
        if (/^In \S+$/.test(term)) return byTerm.get("In queue");
        return null;
    }

    window.DebuggerTerms = {list: TERMS, lookup};
})();
