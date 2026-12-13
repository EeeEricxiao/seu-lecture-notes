# 踩坑清单

按"如果不知道这条会浪费多久"排序。都是真踩过的。

## 转写相关

### 1. 不设 HF_HOME，模型会无限挂起（浪费 2 小时）

`faster-whisper` 首次加载要下模型。不设环境变量时它去连 huggingface.co，
国内网络下**进程活着、但没有任何输出、也没有子进程**，看起来像"在跑"，其实永远不动。

```bash
export HF_HOME=~/SEU课堂/.hf
export HF_ENDPOINT=https://hf-mirror.com
```

`seu.py` 已经默认设好了。如果你自己写脚本，记得设。
判断方法：`lsof -p <pid> | grep hf` 看不到模型文件就是没加载上。

### 2. 把 wav 路径直接传给 transcribe 会报错

```
TypeError: open() got an unexpected keyword argument 'metadata_errors'
```

PyAV 版本太旧，faster-whisper 内部的 `decode_audio` 走不通。
**解法**：用标准库 `wave` 读 PCM，numpy 转 float32（÷32768），把数组传进去：

```python
w = wave.open("x.wav"); n = w.getnframes()
data = np.frombuffer(w.readframes(n), dtype=np.int16).astype(np.float32) / 32768.0
model.transcribe(data, ...)
```

`seu.py` 的 `wav_to_float()` 就是干这个的。

### 3. 让 ffmpeg 直接读 http 视频，慢到不可用

ffmpeg 流式读这个平台的 mp4 大约 2.4 MB/分钟，一节课要几小时。
**必须先 curl 整段下载**（8.5 MB/s，2 分钟），再本地抽音频。

### 4. 无声的课会被当成"已转写"

麦克风没录上的课，VAD 会直接返回 0 段、几秒就"完成"，看起来像正常结束。
判断方法：

```bash
ffmpeg -i lec.mp4 -af volumedetect -f null - 2>&1 | grep mean_volume
# mean_volume: -61.2 dB  → 基本没人声
```

我们遇到过的：机械原理 09-25 两节课 `-61.2 dB`，加 55dB 增益后只转出一句视频水印字幕；
电工电子 09-25 那节 `-58.4 dB`，关掉 VAD 硬转只得到一句「法定人數不足」（典型的静音幻觉）。

**`seu.py run` 已经自动处理**：抽完音频先测平均音量，低于 `--silence-db`（默认 -45）
就跳过并记一行日志，不会白转 20 分钟。

### 5. 幻觉字幕

放视频的片段，whisper 会凭空生成字幕文本。实测输出过 `字幕by索兰娅`
（那是片源自带的水印）。看到莫名其妙的短句，先怀疑是幻觉。

## 浏览器 / 登录相关

### 6. Chrome 136+ 不允许在默认 profile 上开调试端口

用你平时的 Chrome 配置加 `--remote-debugging-port`，Chrome 会**直接退出、不开窗口**。
必须用一个独立目录：`--user-data-dir=/tmp/xxx`。

### 7. headless 不加 --no-sandbox 会崩

macOS 上 `--headless=new` 不加 `--no-sandbox` 会 SIGTRAP / exit 133。
打印 PDF 时也要带上。

### 8. 残留的 headless Chrome 会占住你的 Chrome

后台 headless 进程没退干净时，你点图标只看到"进程已激活"但没有窗口。
清理：

```bash
pgrep -f "user-data-dir=/tmp/你的目录" | xargs kill -9
```

### 9. 打印 PDF 必须指定独立 user-data-dir

沙箱环境下不指定会静默失败（没有任何报错，就是没生成文件）。
`seu.py render` 用的是 `~/SEU课堂/.chrome-render`。

## 产出相关

### 10. 飞书导入：docx 会丢公式，必须用 md 导入

**2026-12-13 订正**——这条以前写的是"飞书不认 LaTeX，公式要转纯文本"。**是错的**。

飞书的 md 导入**完整支持 LaTeX**：`$...$` 会成为真正的行内公式对象
（block 里是 `equation` 元素），`\dfrac`、`\text{中文}`、`\begin{aligned}` 全都能渲染。
所以**不需要**把公式降级成 `a/b` 这种纯文本。

真正的坑是**用错了导入格式**：

| 导入方式 | 公式 | 说明 |
| --- | --- | --- |
| `drive +import --file x.docx --type docx` | ❌ **全丢** | pandoc 生成的 OMML 公式，飞书导入时被丢弃，块内容剩下空格 |
| `drive +import --file x.md --type docx` | ✅ 保留 | 成为 `equation` 元素，渲染正常 |

受控测试（同一份含 5 个公式的文件）：docx 导入后块里只剩
`['行内：电流  单位 A。']`、`['分流 。']` —— **公式凭空消失，正文读起来是断句**；
md 导入后是 `['行内：电流 ', equation, ' 单位 A。']`。

**判据**：不能数 `block_type == 16`（那是独立公式块，行内公式不是）；
要数块 JSON 里的 `"equation"` 元素个数。旧版六份文档全是 **0**，修好后是 488–4150。

### 10b. pandoc 会把转不了的公式原样吐进 PDF（静默，不报错）

**这条 2026-12-13 才被发现，此前 机械力学I + 电工电子 两门课的 PDF 全是乱的。**

pandoc 默认的数学处理器只能把**简单** TeX 转成 Unicode 文本（`u=Ri`、`x^2`、`\alpha` 没问题），
一旦遇到结构化的写法——

```
\frac  \dfrac  \tfrac  \sqrt  \begin{aligned} ... \end{aligned}
```

——它就"转不了"，**只往 stderr 打一条 `Could not convert TeX math ... rendering as TeX` 警告，
退出码仍是 0**，然后把**原始 LaTeX 原样写进 HTML**。于是 PDF 页面上印的是
`$i=\dfrac{\mathrm{d}q}{\mathrm{d}t}$` 这种乱码——对复习的人来说完全不可读。

更坑的是 `\text{总}` 里的反斜杠会被当成转义，渲染出来是 ` ext{总}`。

**修法**：pandoc 加 `--mathml`（`--katex` / `--mathjax` 也能转，但需要联网 CDN，
离线打 PDF 必须用 MathML）。MathML 是 Chrome 109+ 原生支持的，无外部依赖。

```bash
pandoc x.md -f markdown -t html5 -s --mathml -o x.html   # 关键就是 --mathml
```

**为什么潜伏这么久**：① pandoc 退出码是 0，`check=True` 拦不住；
② 构建脚本把 stderr 丢掉了，警告没人看；
③ docx 那条路是好的（pandoc 内部 TeX→OMML 转换器更强，4838 个公式全对），
   所以"打开 docx 检查"永远发现不了——**只有 PDF 坏，而 PDF 是要打印去考场的那个**。

`seu.py render` 已加两处防护：pandoc 加 `--mathml`，且把 stderr 里的
`Could not convert TeX math` 抓出来显式报警。

**自检一条命令**（对每个 pdf 都跑）：

```python
import fitz, re
pat = re.compile(r"\\[a-zA-Z]{2,}|\$[^$]{2,}\$|\\begin\{")
for line in "".join(p.get_text() for p in fitz.open("x.pdf")).split("\n"):
    if pat.search(line): print("乱码:", line[:80])
```

### 10d. 别靠肉眼——用 `mathcheck.py` 一次扫四样

**这三条坑（10/10b/10c）的共同点是：构建退出码 0、docx 打开正常、肉眼看不出。**
所以配套了脚本，配图 skill 的 `scripts/mathcheck.py`（也在
[lecture-figures](https://github.com/EeeEricxiao/lecture-figures) 仓库里）：

```bash
python3 mathcheck.py --dir /path/to/期末复习 \
    --feishu "<docx token>=/path/to/讲义.md"
```

它扫：md 数学段内裸竖线 / PDF 原始 LaTeX 残留 / docx 字面 LaTeX /
飞书公式元素数（对源 md 交叉比对）。**任何一样不是 0 就退出码 1。**

> 飞书那项**必须带源 md**（写成 `<token>=<源md>`）：公式被整份丢掉时
> 文档里可能连断句痕迹都没有，只靠"公式位缺口"启发式会把坏的判成好的（实测踩过）。

`seu.py render` 里也加了对应的 Stderr 报警（`Could not convert TeX math`），
但**光靠退出码拦不住**——pandoc 那种情况退出码就是 0。

### 10c. md 表格里 `$|H|$` 的裸竖线会吃掉整张表

飞书 md 导入解析表格时，**单元格里数学段内的裸 `|` 被当成列分隔符**，整张表被拆散。
症状很隐蔽：pandoc 侧完全正常（HTML `<td>` 数对、无警告），**只有飞书那边少表**——
电工电子讲义 33 张表导入后只剩 28 张。

**修法**：数学段内的裸 `|` 换成 `\vert{}`：

```
$|H_{LP}|$        →   $\vert{}H_{LP}\vert{}$
$|Z|$             →   $\vert{}Z\vert{}$
```

- **必须带 `{}`**：写 `\vert` 会得到 `\vertH`（非法控制序列）；写 `\vert ` 空格会把下标切断。
- `\lvert H\rvert`、`\vert H\vert`、`\|H\|` 也都行，`\vert{}` 最省事（渲染与 `|` 完全一致）。
- 排查要**按 `$` 切分**：`line.split("$")` 后**奇数下标才是数学段**，
  用整行正则会把表格分隔符那些 `|` 也误伤。

```python
segs = line.split("$")
for i in range(1, len(segs), 2):              # 奇数 = 数学段
    segs[i] = re.sub(r"(?<!\\)\|", r"\\vert{}", segs[i])
line = "$".join(segs)
```

> 顺带一提：md 导入还会把 `--toc` 生成的 `Table of Contents` 标题省掉（h1 少一个），
> 并把部分段落变成引用块——都属正常，不影响内容。

### 11. PDF 里中文复制出来是异体字

Chrome 打印的 PDF，文字层把汉字映射到 Kangxi radical（复制得到「⽂明」而非「文明」）。
**视觉正常**，只是搜索/复制会失效。要取文字用 docx。

### 12. 别把视频留着

一节课 1.45GB，36 节就是 50GB。下载完立刻抽音频、删视频，
转写完删音频。一门课最终只占几 MB。

## 思维上的坑

### 13. 关键词打分对"课程介绍"无效

绪论课、导论课基本没有考点，跑出来全是误报。
先看索引里每节的"命中数"，绪论课命中 1–2 条且上下文都是"这门课怎么考核"，
那就别在那儿耗时间。

### 14. 老师说"不考"比"要考"更值钱

一句"这章不考"能省掉一整章复习时间。提取考点时，
`不考/不要求/了解一下就行/自己看` 这些信号的优先级要最高。
