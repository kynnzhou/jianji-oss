# 简记 Web 设计语言规范

> 本文是「简记」Web 端视觉语言的完整交接文档:把这份文件 + 活样例页
> `design/design-language-preview.html` 交给任何人(设计师 / 开发 / AI 编码工具),
> 就能在其他项目复刻出同一套 UI。
> 所有数值均摘自生产 CSS,`文件:行号` 可直接溯源。

## 0. 一句话定位

**Apple HIG × shadcn**(style.css:43 自述):暖米白纸感底色 + 苹果蓝,
克制的线与阴影,信息密度偏高但层级干净。四个关键词:

1. **暖灰米白,不是纯灰白**——背景带一点点暖相(oklch hue 75-85),文字同相暖化;
2. **1px 半透明发丝线**——全站边框都是 oklch 半透明,不用实色边框;
3. **阴影按「离页高度」分三级**——贴页 / 离页 / 模态,浅色很轻、暗色加重;
4. **毛玻璃材质**——侧栏与编辑器头部 `backdrop-filter: saturate(180%) blur(20px)`。

活样例:`design/design-language-preview.html`(直接链接生产 CSS,所见 = 线上)。

## 1. 最快上手:文件构成

| 文件 | 职责 | 复刻时 |
|---|---|---|
| `frontend/theme.css` | Tailwind v4 preflight + **全部颜色/字体 tokens**(:root 在第 2 行)+ Inter/JetBrains Mono 自托管 @font-face | 必抄 |
| `frontend/style.css` | 全部组件样式(2138 行,只写组件不写 tokens) | 按区段抄或整抄 |
| `frontend/dark.css` | 暗色令牌 + 组件覆盖 | 必抄(要暗色) |
| `frontend/admin.css` | 管理台布局,复用主 tokens | 按需 |

加载顺序:`theme.css → style.css → dark.css`(style.css 与 dark.css 均不带 @layer,
靠加载顺序覆盖 preflight)。

## 2. 设计 Tokens

### 2.1 颜色 · 浅色(theme.css:2;sRGB 为近似换算)

| 令牌 | 原值 | ≈sRGB | 用途 |
|---|---|---|---|
| `--bg-page` | `oklch(97.4% 0.004 85)` | `#F8F6F3` | 页面底(暖米白) |
| `--bg-surface` | `#fff` | — | 卡片/栏面 |
| `--bg-sub` | `oklch(95.6% 0.005 85)` | `#F2F0ED` | 次级底(搜索框/选中行) |
| `--bg-elevated` | `#fff`(style.css:36) | — | 浮层专属底 |
| `--text-1` | `oklch(24% 0.004 75)` | `#201F1D` | 主文字 |
| `--text-2` | `oklch(51% 0.011 75)` | `#6A655F` | 次文字/描述 |
| `--text-3` | `oklch(53% 0.011 80)` | `#6F6B65` | 弱文字/meta |
| `--line` | `oklch(45% 0.02 75 / 9%)` | — | 常规发丝线 |
| `--line-2` | `… / 14%` | — | 输入框边/强一线 |
| `--line-faint` | `… / 7%`(style.css:8) | — | 栏与栏的边界(隐约可见) |
| `--accent` | `#0071e3` | — | 苹果蓝,主操作 |
| `--accent-hover` | `#0077ed` | — | hover 加亮 |
| `--accent-soft` | `#0071e31a` | — | 10% 软底 |
| `--danger` | `#ff3b30` | — | 危险/删除 |
| `--warn` | `#b45309` | — | 警告 |
| `--ok` | `#34c759` | — | 成功 |
| `--code-tint` | `#d6336c`(style.css:33) | — | 行内代码着色 |
| `--hover` | `rgba(74,63,43,0.05)`(style.css:7) | — | 全站统一 hover 底 |

accent 派生族(style.css:27-32,`color-mix` 跟随主题色自动换色):
`--accent-ring` 12%(焦点圈)/ `--accent-mark` 20%(搜索命中)/ `--accent-line` 30% /
`--accent-dash` 40% / `--accent-hl` 55% / `--accent-sel` 22%(::selection)。

### 2.2 颜色 · 暗色(dark.css:15-36)

| 令牌 | 原值 | ≈sRGB |
|---|---|---|
| `--bg-page` | `oklch(18% 0.004 80)` | `#121110` |
| `--bg-surface` | `oklch(21.5% 0.004 80)` | `#1A1917` |
| `--bg-elevated` | `oklch(24.5% 0.006 80)` | `#211F1D` |
| `--bg-sub` | `oklch(27.5% 0.005 80)` | `#292725` |
| `--text-1 / 2 / 3` | `oklch(97% / 68% / 66% …)` | `#F6F5F3 / #9B9891 / #95928B` |
| `--accent` | `#0a84ff`(hover `#409cff`) | — |
| `--danger / --warn / --ok` | `#ff453a / #ffd60a / #30d158` | — |
| `--code-tint` | `#ff7eb0` | — |

暗色规则:**阶梯代替阴影**——背景整体下压,浮层用 elevated 档 + 顶边高光
`--edge-hi: inset 0 1px 0 rgba(255,255,255,0.07)` 撑层级;三级阴影同步加深
(dark.css:23-25);发丝线减淡一档。

### 2.3 几何与排版(style.css:3-15)

| 组 | 值 |
|---|---|
| 圆角五档 | `--r-xs 4 / --r-sm 8 / --r-md 12 / --r-lg 16 / --r-full 999px` |
| 字号九档 | `--fs-meta 11 / fs-1 12 / fs-2 13 / fs-3 14 / fs-4 16 / fs-5 20 / fs-title 26` + 阅读档 `fs-read 15` + `fs-display 28px` |
| 间距 | `--sp-1 4 / sp-2 8 / sp-3 12 / sp-4 16 / sp-5 24 / sp-6 32px` |
| 字重三档 | `--fw-med 500 / --fw-semi 600 / --fw-bold 700` |
| 行高四档 | `--lh-tight 1.3 / snug 1.5 / normal 1.65 / relaxed 1.8` + 阅读 `--lh-read 1.75` |
| 字距三档 | 标题 `-0.025em` / 小标题 `-0.015em` / 眉题 `+0.02em`(大字收紧、小标签放疏) |

### 2.4 阴影三级 + 材质(style.css:17-19, 35-38)

```css
--lift-1: 0 1px 2px rgba(0,0,0,.08),  0 4px 12px rgba(0,0,0,.10);  /* 贴页:悬停卡/补全 */
--lift-2: 0 2px 8px rgba(0,0,0,.10),  0 12px 28px rgba(0,0,0,.14); /* 离页:右键菜单/下拉 */
--lift-3: 0 4px 16px rgba(0,0,0,.12), 0 24px 64px rgba(0,0,0,.22); /* 模态:弹窗/命令面板 */
--float-pop: var(--lift-3);              /* 弹窗族统一用;暗色降为 lift-2 */
--edge-hi: inset 0 0 0 0 transparent;    /* 暗色:inset 0 1px 0 rgba(255,255,255,.07) 顶边高光 */
--inset-field: inset 0 1px 2px rgba(0,0,0,.05); /* 输入框场域内阴影 */
```

### 2.5 动效与层级(style.css:20-25, 1806-1816)

- 时长三档:`--dur-ctl 120ms`(控件)/ `--dur-panel 180ms`(面板)/ `--dur-overlay 250ms`(浮层);
- 标准 ease `cubic-bezier(0.25,0.1,0.25,1)`;spring 两档 `cubic-bezier(0.34,1.56,0.64,1)`(带回弹,用于按压/toast);
- z-index 十档令牌:modal 200 / pane 240 / nav 260 / graph 280 / auth 300 / float 400 / menu 420 / card 430 / ctx 450 / lightbox 500。

### 2.6 字体(theme.css:2)

```css
--font-apple: "Inter Variable", -apple-system, BlinkMacSystemFont, "SF Pro Text",
              "Segoe UI", "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", Roboto, sans-serif;
--mono-apple: "JetBrains Mono Variable", "SF Mono", "Cascadia Code", Consolas, Menlo, monospace;
```

Inter 与 JetBrains Mono 为自托管 variable woff2(`frontend/vendor/`,
theme.css @font-face)。其他项目引用 theme.css 时字体相对路径跟随 CSS 文件解析,
把两个 woff2 一起拷走即可;不想带字体就删 @font-face,栈会自然回退到系统字体。

## 3. 暗色模式机制(dark.css:1-61)

**双通道**:默认跟随系统 `@media (prefers-color-scheme: dark)` + `:root:not([data-theme="light"])`;
用户强制 `:root[data-theme="dark"] / "light"`,存 `localStorage['jianji.theme']`,
页面头部预渲染防闪。两通道各写一份同选择器规则。**换肤只换令牌,组件不用改**——
前提是你也把颜色全部走 var()。

## 4. 布局骨架

```
.app(flex,100dvh,bg-page)
├─ .pane-notebooks  232px  浅色毛玻璃 rgba(255,255,255,.72)+blur(20) saturate(180%)   (style.css:80)
├─ .pane-notes      280px  bg-surface + 右 1px line-faint                              (:206)
├─ .pane-editor     flex:1 bg-surface;头部 .editor-header padding 10×16,毛玻璃 .85      (:321)
└─ .pane-chat       绝对定位右侧 340px,左投影 -8px 0 28px,滑入滑出                      (:528)
```

- 断点:≤900px 中栏收到 230px;≤768px 栏全部抽屉化、弹窗全屏、设置导航变横滑 tab(style.css:1085-);
- AI 面板是浮层,盖在编辑器右侧 340px 上;面板开着时(>768px)编辑器的头部与工具栏把这块地方让出来
  (「置顶 / 分享 / 更多」和工具栏靠右的按钮才点得到;头部放不下时这三个按钮折到第二行),正文区不变;
- ≤768px「当前显示哪一栏」记在 `#app[data-m-pane]`(notebooks / mid / chat / editor,唯一写入点 `showMobilePane`),
  与桌面端的 `left-hidden / mid-hidden / chat-hidden` 折叠开关互不影响——窗口拉回桌面宽度后桌面布局原样;
- 专注模式:三栏隐藏,正文居中 720px(:1404);
- 编辑器排版:标题 `fs-display 28px/700` + 负字距,正文 `fs-read 15px / lh 1.75`(:396,:444);
  预览 Markdown h1 26 / h2 20 / h3 16(:1654-1656);
- 品牌位:28px 圆角 mark + `fs-3/700` 产品名(:100-105);
- 空状态统一「图标 + 标题 + 说明」三段式,text-3 居中(:1630)。

## 5. 组件规格

### 5.1 设置中心(Round24,style.css:716-796)

居中大弹窗,**左侧分类导航 + 右侧内容区**,不跳页:

| 部件 | 值 |
|---|---|
| `.settings-mask` | 同弹窗遮罩,padding 24px,z-index 270 |
| `.settings-center` | `min(1080px, 100vw-48) × min(760px, 100dvh-48)`(min-height 520),bg-elevated,1px line,r-lg 16,`float-pop` 阴影 + 顶边高光 |
| `.settings-head` | min-height 68px,padding 14/18/13/22,底部 1px line,bg-surface;左侧标题+一句说明,右上关闭钮 |
| `.settings-layout` | grid `220px + 1fr` |
| `.settings-nav` | padding 14px 10px,bg-sub 底,右 1px line,纵向 gap 3 |
| `.settings-nav-item` | min-height 40,padding 8×11,r-sm,text-2;hover = text-1 + bg-surface 70%;**选中 `.on` = accent 文字 + bg-surface 实底 + lift-1 + 600 字重** |
| `.settings-content/-pane` | 内容区 bg-page;pane 宽 `min(800px,100%)` 居中,padding 28 30 36 |
| `.settings-page-title` | h3 21px 负字距 + p 一句说明(fs-2 text-2),下距 20 |
| `.settings-card` | mb 14,padding 16,1px line,r-md 12,bg-surface |
| `.settings-card-head` | mb 13;h4 = fs-2 700 + p = fs-1 text-3(每卡先说「这是什么」) |
| `.settings-grid/-field` | 两列 grid gap 12;field 内 gap 6、标签 fs-1 600;`-wide` 通栏 |
| `.settings-admin-badge` | pill(3px 7px,r-full),accent 字 + accent-soft 底,fs-meta 600 |
| `.settings-actions` | sticky bottom 毛玻璃操作条(bg-page 92% + blur 12) |
| ≤768px | mask 归零、center 全屏无圆角、nav 变横滑 tab、grid 单列 |

### 5.2 控件族

| 组件 | 值 |
|---|---|
| `.ghost-btn`(:355) | 透明底文字钮:inline-flex gap 5,padding 4×8,fs-2,r-sm;hover `--hover`;**按压 scale(0.94)**;`.sm` = 2×10 + 11px;`.primary` = accent 实底白字;`.danger` = 红字红边 |
| `.icon-btn`(:110) | 30×30,r-sm,透明底 text-2;hover = text-1 + hover 底 |
| `.modal-mask`(:661) | fixed 全屏,`rgba(29,29,31,0.4)` + `blur(4px)`;`.modal` 400px(r-lg,padding 24×32,float-pop);`.wide` 600px |
| `.modal-input`(:681) | 高 40,padding 0 12,1px line-2,r-sm,**inset-field 内阴影**;focus = accent 边 + `0 0 0 3.5px accent-ring` |
| `.switch`(:1004) | 轨道 38×22 `#d4d8e0` 全圆角,白钮 16px 带 1px 投影;选中变 accent 并位移 16px |
| 搜索框(:236) | 高 34,bg-sub 无边框;focus = bg-surface + accent 边 + 3.5px ring |
| 分段/范围 pill(:248) | `3px 9px` r-full fs-meta;选中 = accent-soft 底 + 半透明 accent 边 |
| 下拉(:698) | `appearance:none` + currentColor 自绘 chevron(暗色自动正确);`.sel-sm` 34px |

### 5.3 浮层族(按离页高度选阴影)

| 组件 | 值 |
|---|---|
| Toast(:1070) | 底部居中 28px,**bg=text-1 反色白字**,r-full,padding 8×16,lift 级投影,spring 入场;支持带动作按钮 |
| 右键菜单 `.ctx-menu`(:1732) | min-width 176,bg-elevated,1px line-2,r-sm,**lift-2 + edge-hi**,padding 4;项 7×10 r-xs,危险项红字,右侧 kbd 提示(fs-meta text-3) |
| 命令面板 `.cmdk-panel`(:1524) | `min(560px,92vw)` max-h 60vh,顶部 12vh,`float-pop + edge-hi`;输入框无边框、focus 时 accent 下划线;分组眉题大写 + 0.05em;选中项 bg-sub + accent 字 |
| 悬停卡/补全 | lift-1;弹窗族 lift-3(float-pop) |

### 5.4 列表与标签

| 组件 | 值 |
|---|---|
| 笔记本项(:122) | padding 8×8,r-sm,hover hover 底;**触屏(pointer:coarse)hover 显形钮一律常驻**(:280) |
| 笔记项 `.note-item`(:256) | padding 10×12,r-sm;hover hover 底;选中 = bg-sub + `inset 0 0 0 1px line`;标题 fs-2 600 截断,摘要 fs-1 text-2,meta fs-meta text-3 |
| 标签 `.note-tag`(:285) | pill:fs-meta,padding 1×8,bg-sub + 1px line;**彩色档**按标签色相 `hsl(var(--th),68%,95%)` 底 / `45%,32%` 字 / `55%,88%` 边(:296;对比度实测过 WCAG AA,色相来自 OKLCH 均匀 hash) |
| 命中高亮 `mark`(:304) | accent-mark 底 + 700 字重,不换字色 |
| 徽章 `.hit-badge`(:305) | pill,accent 字 + accent-soft 底 + accent-line 边 |

### 5.5 AI 问答栏(:527-586)

用户气泡 = accent 实底白字,圆角 `r-lg r-lg r-xs r-lg`;AI 气泡 = surface + 1px line,
镜像圆角;栏宽 340px,消息区 bg-page。头部状态行固定一行,放不下时末尾省略、全文在 `title`;
模型下拉可见时状态行不再重复模型名。

## 6. 交互原则(样式背后的纪律)

1. **鼠标全流程可达,键盘只做加速器**:一切 hover 显形的操作,键盘用户有
   `:focus-visible` 全组件 2px accent 焦点环(:1663);命令面板 Ctrl+P;
2. **触屏无 hover**:粗指针设备上 hover 显形钮一律常驻显示(:280);
3. **反馈不靠猜**:busy 按钮禁用+转圈、保存徽标、可带动作的 toast;
4. **误触低成本**:危险操作红色 + uiConfirm 确认弹窗;按压 scale(0.94) 全站统一;
5. **层级克制**:结构「靠感受不靠看见」——编辑器聚焦时左栏退到 0.55 透明度、hover 即恢复(:92);
6. **对比度实测**:文字/标签对比度过 WCAG AA(浅色最低 4.54:1、暗色 6.79:1,:294);
7. **下拉/图标不自创**:全站一套 17px 线性图标(`.ic`,stroke-width 1.75 圆端,:50)。

## 7. 复刻指引

**最小信息集**(照抄这几段就有 90% 观感):

1. `theme.css:2` —— 全部颜色/字体令牌;
2. `dark.css:11-61` —— 暗色令牌;
3. `style.css:3-38` —— 圆角/字号/间距/阴影/动效/z-index 令牌;
4. `style.css:655-796` —— 弹窗 + 设置中心;
5. `style.css:355-374`(ghost-btn)、`:110-117`(icon-btn)、`:681-708`(输入/下拉)、`:1004-1018`(开关);
6. 布局与列表:`style.css:76-330`;浮层:`:1069-1080`(toast)/`:1522-1548`(命令面板)/`:1731-1742`(右键菜单)。

**两条路线**:

- **同栈(Web 原生 CSS)**:三个文件整拷(theme.css + style.css + dark.css),
  连注释一起带走——注释里记着每条数值的决策原因;删掉用不到的组件区段即可;
- **异栈(React/Tailwind/Flutter…)**:把 §2 的 tokens 表转成你栈里的 design tokens
  (CSS vars / tailwind.config / ThemeData),再照 §5 的尺寸表重写组件。
  安卓端就是这么做 mirror 的:`mobile/lib/core/theme.dart` 头注「令牌镜像 theme.css
  与 dark.css,oklch 换算 sRGB,**改令牌先改 CSS 再同步**」。

**三条纪律**(复刻走样的常见原因):

1. 颜色一律走 var(),**禁止写死十六进制**(accent 派生族靠 color-mix 自动换肤);
2. 边框只用 1px 半透明发丝线,阴影按离页高度选档,不自由发挥;
3. 字号只在九档里选,间距只用 4 的倍数。

## 8. 「跟别人说」模板

**30 秒口头版**:

> 我们这套 UI 是「Apple HIG × shadcn」:暖米白底(#F8F6F3)配苹果蓝
> (#0071e3,暗色 #0a84ff),信息密度偏高但层级干净——1px 半透明发丝线、
> 按离页高度分三级阴影、圆角 8-16px、字号 11-16px、Inter + 苹方字体栈、
> 浅色毛玻璃侧栏;设置中心是居中大弹窗左导航右内容;暗色跟随系统可强制,
> 换肤只换 CSS 变量。完整数值见 docs/design-language.md,
> 打开 design/design-language-preview.html 就是效果基准。

**给 AI 编码工具的 prompt 短版**(直接粘贴):

> 请把本项目的 UI 改成与「简记」一致的设计语言。参照两个文件:
> ① docs/design-language.md(完整 tokens 与组件规格,数值以此为准);
> ② design/design-language-preview.html(活样例,直接链接生产 CSS 的视觉基准)。
> 硬性纪律:所有颜色用 CSS 变量不写死;边框一律 1px 半透明(oklch / 9%-14% alpha);
> 阴影只用三级 lift 令牌;字号限 11/12/13/14/15/16/20/26/28;间距 4 的倍数;
> 圆角限 4/8/12/16/full;按压反馈 scale(0.94);焦点环 2px accent outline;
> 暗色模式双通道(prefers-color-scheme + data-theme),只换令牌不改组件。

---
*数值快照于 2026-10-07(v1.0.37 开发中)。以生产 CSS 为唯一准绳,本文只是导读。*
