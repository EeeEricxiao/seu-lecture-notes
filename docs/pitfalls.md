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

### 6. `login` 的探活接口挂了，登录成功也永远等不到（浪费半小时）

`login` 靠 `/v1/myself/curriculum?acteId=37` 探测会话是否建好，而**这个接口会稳定返回 500**
（平台其它接口都正常）。于是你在浏览器里明明已经登录进课程平台了，脚本还是死等。

**绕过**：让 Chrome 起在调试端口（`login --port 9229`，默认就是 9229），然后用 CDP 拿 cookie：

```python
# Runtime.evaluate 里 fetch 一个可用的接口确认已登录，例如
#   /v1/subject_vod_list_new?...&teclIds=159214   → 200
# 再用 Network.getAllCookies 抽 seu.edu.cn 域的 cookie，
# 写进 ~/SEU课堂/.cookies.txt（每行 Name=Value，chmod 600）。
```

`seu.py lectures` 只依赖 `subject_vod_list_new`，**cookie 拿到手就完全可用**，不必管 500。

### 7. Chrome 136+ 不允许在默认 profile 上开调试端口

用你平时的 Chrome 配置加 `--remote-debugging-port`，Chrome 会**直接退出、不开窗口**。
必须用一个独立目录：`--user-data-dir=/tmp/xxx`。

### 8. headless 不加 --no-sandbox 会崩

macOS 上 `--headless=new` 不加 `--no-sandbox` 会 SIGTRAP / exit 133。
打印 PDF 时也要带上。

### 9. 残留的 headless Chrome 会占住你的 Chrome

后台 headless 进程没退干净时，你点图标只看到"进程已激活"但没有窗口。
清理：

```bash
pgrep -f "user-data-dir=/tmp/你的目录" | xargs kill -9
```

### 10. 打印 PDF 必须指定独立 user-data-dir

沙箱环境下不指定会静默失败（没有任何报错，就是没生成文件）。
`seu.py render` 用的是 `~/SEU课堂/.chrome-render`。

## 产出相关

### 11. 飞书导入不认 LaTeX

`$$...$$` 和 `\frac` 在飞书 markdown 导入后会原样显示成代码。
公式要转成纯文本（`\frac{a}{b}` → `a/b`，`σ`直接写字符）。
模板里已经避开 LaTeX 语法。

### 12. 裸 `---` 会被 pandoc 当成 YAML 头，整份文件转不出来

md 里列表项或引用块后面的 `---` 分隔线，pandoc 会当 front matter 起始，报
`Error parsing YAML metadata ... did not find expected comment or line break`、`exit status 64`。
**全量替换成 `* * *`**（一份讲义常有几十处）。

### 13. LaTeX 的 `\mu` 会撞上 pandoc 数学解析

`\text{ \mu V}` 报 `Could not convert TeX math ... unexpected "\\"`。
改成 `\ \mu\text{V}`（单位放 `\text{}` 外）。**能不用 LaTeX 就写纯文本**，省掉这一类问题。

### 14. PDF 图看不清，是 pandoc 默认样式压的

pandoc 的 HTML 默认注入 `body{max-width:36em}`（=351pt），A4 有 182mm 可用宽度却只用 124mm。
`seu.py render` 现在自动引用 `templates/render.css`（`max-width:46em` + 图片
`max-height:190mm` + `page-break-inside:avoid`）。图宽应在 350pt 以上（实测 448pt）。

### 15. 飞书 import 用绝对路径会被拦

报 `unsafe file path: ... is outside the built-in allowlist`。**先 `cd` 到文件所在目录，
用相对路径** `--file "./x.docx"`。另外参数名别记错：`drive +delete` 是 `--file-token`，
`wiki +node-delete` 是 `--node-token`；`wiki +node-list` 列子节点经常返回空，不可靠。

### 16. PDF 里中文复制出来是异体字

Chrome 打印的 PDF，文字层把汉字映射到 Kangxi radical（复制得到「⽂明」而非「文明」）。
**视觉正常**，只是搜索/复制会失效。要取文字用 docx。

### 17. 别把视频留着

一节课 1.45GB，36 节就是 50GB。下载完立刻抽音频、删视频，
转写完删音频。一门课最终只占几 MB。

## 思维上的坑

### 18. 关键词打分对"课程介绍"无效

绪论课、导论课基本没有考点，跑出来全是误报。
先看索引里每节的"命中数"，绪论课命中 1–2 条且上下文都是"这门课怎么考核"，
那就别在那儿耗时间。

### 19. 老师说"不考"比"要考"更值钱

一句"这章不考"能省掉一整章复习时间。提取考点时，
`不考/不要求/了解一下就行/自己看` 这些信号的优先级要最高。

## 环境依赖相关

### 20. 整个转写链路依赖 `/private/tmp/asrl2`，而 `/private/tmp` 会被系统清空

`faster-whisper` 和 `imageio-ffmpeg` 是装在 `/private/tmp/asrl2` 里、靠
`PYTHONPATH=/private/tmp/asrl2` 注入的（DSH 自带 python 装不上某些依赖）。
**`/private/tmp` 被清理后整条链路直接报废**，报
`ImportError: cannot import name 'WhisperModel' from 'faster_whisper' (unknown location)`。

```bash
# 重建（依赖冲突 warning 可忽略）
/opt/anaconda3/bin/python3 -m pip install --target /private/tmp/asrl2 \
    --upgrade faster-whisper==1.2.1 imageio-ffmpeg
```

**更稳的做法**：把它装到一个不会被清的地方，例如
```bash
python3 -m pip install --user --upgrade faster-whisper==1.2.1 imageio-ffmpeg
```
然后 `seu.py doctor` 就能直接看到 ✅（现在 doctor 报 ❌ 就是因为只认当前解释器的 site-packages）。

同理 **whisper 模型也不要放 `/private/tmp/hfcache`**——实测被清空过（blobs 变 0 字节），
放 `~/SEU课堂/models/` 下并用 `--model <路径>` 指过去。hf-mirror 对 hub 客户端限流时，
用 `curl -L -C -` 直接下并**校验字节数**（例：faster-whisper-small 的 `model.bin` 必须是
483,546,902 B；只下到一半会让 ctranslate2 报
`Variable 'encoder/layer_8/ffn/linear_1/weight' has an invalid payload size`）。
