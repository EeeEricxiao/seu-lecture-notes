# seu-lecture-notes

把东南大学的课堂回放，变成能直接拿来复习的东西。

不是全量转写——**重点是抓老师口头说的"考什么、怎么考"**，那是课件上没有、
也搜不到的信息。跑完一门课，你会得到三份文件：

| 产出 | 内容 |
|---|---|
| 课堂考点总表 | 老师说"要考/不考/必考"的原话 + 时间戳，按章节分档 |
| 期末完全讲义 | 按教材章节写的讲义，只看它就能学会 |
| 例题与作业题专册 | 课上例题 + 变式题，先题后解，能脱稿重做 |

## 它到底做了什么

```
登录平台 → 抓课次(含视频直链 + 平台自带的课件OCR)
   → 下载录像 → 抽音频 → 删视频 → 本地语音转写
   → 关键词定位"考点句" → 按章归属 → 你（或模型）写三份产出
```

关键设计：

- **视频不留**：1.45GB 的视频抽出 92MB 音频就删，音频转完也删，
  一门课最终只占几 MB 文本。36 节课不会吃掉你的硬盘。
- **断点续跑**：每节独立落盘，中断了重跑只补没做的。
- **多进程分片**：`--shard 1 --shards 2` 起两个进程，速度翻倍。
- **热词表**：用课件文字喂给转写模型，专有名词准确率明显提升。
- **无声课自动跳过**：抽完音频先测平均音量，麦克风没录上的课直接跳过，
  不浪费 20 分钟转一节课的"空气"。这类课在真实课表里比想象的多（我们遇到 3 节）。
- **课件 OCR 复用**：平台自己做过幻灯片文字识别，直接拿，不用自己搞 OCR。

## 安装

```bash
unzip seu-lecture-notes-1.0.0.zip
cd seu-lecture-notes
bash install.sh
python3 seu.py doctor
```

需要：Python 3.9+、Chrome 或 Edge、pandoc（转 docx/pdf 用）。

## 用法

```bash
python3 seu.py login                  # 弹浏览器登录一次（cookie 几小时后失效）
python3 seu.py courses                # 这学期有哪些课
python3 seu.py lectures 机械原理       # 抓课次 + 课件 OCR
python3 seu.py hotwords 机械原理       # 生成专业词表，30 秒
python3 seu.py run 机械原理 --threads 5
python3 seu.py digest 机械原理 --strong
python3 seu.py render 考点版.md --pdf
```

## 中途停了、过几周接着做

一门课 30 多节，一次跑不完很正常。这套工具的续跑规则很简单：**状态全在磁盘上**。

```bash
python3 seu.py status            # 哪门课转了哪些、还差几节
python3 seu.py run 数据结构       # 已完成的节按 id 自动跳过
```

期末补新课：`login` → `status` → `lectures <课程>`（补进新节次）→ `run`。
已有转写不会被覆盖。

交付物也有硬规矩：每门课**只有三份固定文件**（考点总表 / 讲义 / 题册），
补内容是在原文件上改，不新建 `v2`、`补充`、`最终版`。
完整规则见 [`docs/resume-protocol.md`](docs/resume-protocol.md)。

## 速度参考

10 核 / 16GB 的 Mac，`small` int8 模型，CPU 转写：

- 下载：8.5 MB/s，一节课 1.45GB 约 2 分钟
- 转写：一节课 45 分钟，15–25 分钟（3× 实时左右）
- 双进程：约 14 分钟产出一节 → **36 节课约 8–10 小时**

想更准用 `--model medium`（慢 3 倍），想更快用 `--model tiny`（能听懂但不准）。

课堂录音推荐开这套参数，实测比默认快 1.7 倍且能防卡死：

```bash
python3 seu.py run <课程> --shards 2 --shard 1 --threads 5 \
  --beam 1 --vad-silence-ms 2000 --silence-db -55
```

## 它做不到什么

- **看不见板书和插图**。转写只有语音。老师的机构简图、受力图、几何作图，
  需要你自己看视频或拍照。补图请用配套项目
  [`lecture-figures`](https://github.com/EeeEricxiao/lecture-figures)。
- **判断不了"是不是考点"**。脚本只按关键词圈出可疑段落，
  真假要人读。老师开玩笑说"这个要考吧"也会被圈出来。
- **只对东南大学这套平台有效**。接口是逆向 `cvs.seu.edu.cn` 得到的，
  换学校要重写 `docs/platform-api.md` 里那套端点。
- **没有回放的课做不了**。通识课、研讨课经常不录，只能靠课件。

## 使用边界

- 只用于**自己账号、自己已选课程**的复习。
- 不要外传录像、不要做成公开资料。cookie 在 `~/SEU课堂/.cookies.txt`，
  那是你本人的登录凭据，别提交到任何仓库。
- 平台的接口随时可能改，改了就按 `docs/platform-api.md` 自己抓一次。

本项目是个人学习工具，与东南大学官方无关；接口来自公开前端资源的分析，未做任何越权访问。

## 目录

```
seu-lecture-notes/
├── seu.py                    命令行入口（所有功能都在这里）
├── SKILL.md                  给 AI agent 用的执行手册
├── install.sh                一键装依赖
├── requirements.txt
├── docs/
│   ├── platform-api.md       端点、参数、返回值（逆向所得）
│   ├── pitfalls.md           真踩过的 20 个坑
│   ├── resume-protocol.md    接力规则 + 模拟卷任务规则
│   └── output-spec.md        三份文件的结构与写法
└── templates/                三份产出模板 + render.css（PDF 样式）
```

数据默认在 `~/SEU课堂/`，可以用 `SEU_ROOT` 环境变量改。

> 装好之后先跑 `python3 seu.py doctor`，缺什么它会直接告诉你。
