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

### 10. 飞书导入不认 LaTeX

`$$...$$` 和 `\frac` 在飞书 markdown 导入后会原样显示成代码。
公式要转成纯文本（`\frac{a}{b}` → `a/b`，`σ`直接写字符）。
模板里已经避开 LaTeX 语法。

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
