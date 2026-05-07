"""Read-only tutorial document inserted for every new account."""
from __future__ import annotations


DEMO_TITLE = "📖 入门教程（只读）"

# Plain markdown — tiptap-markdown will render it as styled WYSIWYG content.
DEMO_CONTENT = """# 欢迎来到 写稿

这是一份**只读**的入门示例文档，用来介绍编辑器与 AI 助手的常用功能。删除/修改都会被拒绝；
你可以随时打开它来对照参考。

---

## 1. 顶部工具栏（最常用）

工具栏覆盖了一份辩论稿需要的所有格式：

- **H1 / H2 / H3** — 标题层级
- **B / I / S** — 粗体 / 斜体 / 删除线
- **`<>`** — 行内代码
- **`{ }`** — 代码块
- **"** — 引用（用来贴对方的话）
- **• / 1.** — 项目符号 / 编号列表
- **🔗** — 链接
- **HR** — 分隔线
- **↶ / ↷** — 撤销 / 重做

> **提示**：编辑器是「所见即所得」的；不需要写任何 markdown 符号——直接点工具栏即可。

---

## 2. 选中文字后的 AI 操作

选中一段文字（≥ 20 字）时，会在工具栏下方出现一个浮动条：

- **概括** — 把选中文字精炼为 1-3 句话，**直接替换**原文。
- **整理结构** — 选中较长（≥ 200 字）的杂乱文段，AI 会用合适的小标题/列表帮你重组，并附加在文末。

复制粘贴一段文字进来时，编辑器会自动选中粘贴部分，方便你立即「概括」。

---

## 3. AI 命令按钮

工具栏里还有三颗 `/` 按钮，常用于辩论稿：

1. **/搜证据** — 两种检索方式
   - **网络关键词** — 通过 DuckDuckGo 抓取相关网页摘要。
   - **LLM 自然语言** — 在内置语料库中检索，**所有引用都会逐字校验**，避免胡编乱造。
2. **/反驳** — 把你的论点贴进去，AI 列出其中的逻辑漏洞、事实错误、滑坡谬误等。
3. **/反方论点** — 输入辩题与立场，AI 会替你生成「对手会怎么打你」的强论点，便于做对抗性准备。

每条结果都可以一键插入文档末尾。

---

## 4. 底部「💡 建议」浮窗

写到 80 字以上时，AI 会在你停下笔约 8 秒后自动审稿，并把建议放到屏幕**左下角**的浮窗里：

- 类别有：冗余 / 模糊 / 过长 / 逻辑 / 口语 / 其它
- 每条都附带建议改写
- 点 **采用** 一键替换，点 **忽略** 跳过

不打扰写作，但随时可以参考。

---

## 5. 任务（顶部 📋 面板）

文档顶部的任务面板可以让你**直接给协作者派活**。在输入框里写：

```
@brian 写引言 -ddl 16:00
@all 周末前确定立论方向 -ddl 2026/05/10 22:00
```

- `@昵称` 自动指派给昵称对应的协作者；`@all` 是给所有人。
- `-ddl` 后面可写 `yyyy/mm/dd hh:mm`、`yyyy-mm-dd`、或仅 `hh:mm`（已过则顺延到明天）。
- 任务自带打勾，做完了点一下复选框即可。

任务的截止时间会**自动出现在 日历 页**——你可以点日历上的任务直接跳回它所在的文档。

---

## 6. 协作 / 分享

点右上角「**分享**」可以生成两种链接：

- **只读** — 队友能看到内容但改不了。
- **可编辑** — 双方实时同步：你打字时对方屏幕上立刻出现，反之亦然。

打开分享链接的队友会**自动加入**他/她自己的「我的文档」侧边栏，下次直接从那里访问。

「分享」面板里还能 **导出 .md** 或 **导出 PDF**，方便发给评委或交作业。

---

## 7. 自动联想

写到第 2 个字时，编辑器会根据当前文档已有词频弹出**自动补全**：

- **Tab** 接受最高频的候选
- **↑ / ↓** 切换候选
- **Esc** 关闭

它只看你这篇文档，所以越写越「懂你」的用词。

---

## 8. 表中目录

右侧的 **目录** 会实时根据 H1/H2/H3 列出章节，点击即可跳转。
工具栏的「隐藏目录 / 显示目录」按钮可切换显示。

---

## 9. 一些小提示

- **回车** 就是新段落，**Shift+回车** 是软换行。
- 工具栏左上角的 **撤销 / 重做** 同样响应 `Ctrl+Z` / `Ctrl+Y`。
- 图片暂未支持——可以用「**`{ }`** 代码块」放伪代码、辩证逻辑图等。

祝写得顺利 🎤
"""


def ensure_demo_doc(conn, user_id: int) -> None:
    """Insert (or restore) the demo doc for `user_id`. Idempotent.

    A doc is "the demo" iff `is_demo = 1`. We never overwrite a user's edits to
    other docs; we only ensure exactly one demo row exists with the canonical
    body. (If the user somehow deleted the row server-side, calling this again
    re-creates it.)
    """
    row = conn.execute(
        "SELECT id FROM documents WHERE owner_id = ? AND is_demo = 1",
        (user_id,),
    ).fetchone()
    if row:
        # Refresh content in case we ship a newer demo. Title stays put.
        conn.execute(
            "UPDATE documents SET content = ? WHERE id = ?",
            (DEMO_CONTENT, row["id"]),
        )
        return
    conn.execute(
        "INSERT INTO documents (owner_id, title, content, is_demo) VALUES (?, ?, ?, 1)",
        (user_id, DEMO_TITLE, DEMO_CONTENT),
    )
