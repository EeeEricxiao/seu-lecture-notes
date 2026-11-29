# 平台接口（逆向所得，2026-11 验证可用）

平台：`https://cvs.seu.edu.cn`，科达 KIAF 门户 + 自有资源管理前端。
前端是 Vue SPA，**所有接口都要求登录态**，匿名访问一律 nginx 404 或 401。

## 一、怎么找到真正的 API 前缀

页面 HTML 只是个壳，真正的运行时配置在：

```
https://cvs.seu.edu.cn/jy-application-resourcemanage-ui/static/config/global-production.json
```

返回：

```json
{
  "BASE_URL": "/jy-application-resourcemanage",
  "CLIENT_SIGN": "jy-application-resourcemanage-ui",
  "MENU_SIGN": "jy-application-resourcemanage",
  "APPLY_ID": "jy-application-resource-manage",
  "PLAY_TYPE": "hls",
  "AJAX": {"withCredentials": true}
}
```

所以**真实 API 前缀是 `https://cvs.seu.edu.cn/jy-application-resourcemanage`**。
少了这一段，任何路径都是 404——我们当初猜了半天 `/api/v1/...`、`/prod-api/...` 全是白费。

> 平台改版时，先抓这个 json，再顺着 `main.*.js` 里的 chunk 找端点常量。
> 端点字符串通常定义在懒加载 chunk（`static/js/9771.*.js` 这类）里。

## 二、鉴权

- 方式：**Cookie**（不是 Bearer token）
- cookie 域：`cvs.seu.edu.cn` 下有 `SESSION`、`jy-application-resourcemanage`、`jy-portal`、`route`；
  `auth.seu.edu.cn` 下有 `TGT`
- 失败表现：
  - `{"code":"-1","message":"用户未登录或登录已过期","status":500}`
  - 或 HTTP 401 + `WWW-Authenticate: Basic realm="Realm"`
- 有效期：服务端 session，实测几小时；CAS 参数里 `maxAge=1800`（30 分钟）指的是票据刷新窗口

**关键的一点**：统一认证登录完不算完。必须再导航到
`https://cvs.seu.edu.cn/jy-application-resourcemanage-ui/`（应用本体）走一次 OAuth，
让平台建立 app 级 session，接口才会 200。只停在 `/#/unify-portal` 仍然 401。

试过的错误路线（别再走）：

| 做法 | 结果 |
|---|---|
| 复制 Chrome profile 里已过期的 cookie | 服务端 session 已失效，仍旧 401 |
| 从 sessionStorage 取 `KIAF_STORAGE_KEY_JWT_TOKEN` 当 `Authorization` | 所有接口变 500 |
| 从钥匙串取 Chrome Safe Storage 解密 cookie | 沙箱下 `security find-generic-password` 挂死 |
| 用默认 user-data-dir 开 `--remote-debugging-port` | Chrome 136+ 直接退出，不开窗口 |

## 三、端点清单

所有请求都带：

```
Cookie: <整串>
Accept: application/json, text/plain, */*
Referer: https://cvs.seu.edu.cn/jy-application-resourcemanage-ui/
```

### 3.1 我的课表

```
GET /v1/myself/curriculum?acteId=37
    &courBeginTime=2026-08-01 00:00:00
    &courEndTime=2027-02-01 00:00:00
    &page.pageIndex=1&page.pageSize=1000
```

- `acteId`：37 = 当前学期，36 = 上一学期
- **日期必须带时分秒**，只给 `2026-08-01` 会 500「服务内部异常」
- 返回 `data.records[]`，每条含 `subjName`、`teclId`、`clroName`、`courBeginTime`、`courEndTime`、`weekNo`

### 3.2 某门课的所有课次

```
GET /v1/subject_vod_list_new?page.pageIndex=1&page.pageSize=1000&teclIds=158288
```

- 返回 `data.records[]`，**每节课一条**，`id` 字段就是下面要用的 `courseId`
- `teclIds` 是课程 id（不是 courseId），从课表里拿

### 3.3 视频直链

```
GET /v1/course_vod_urls_new?courseId=1777567
```

返回 `data.courseVodViewList[]`，**每节课 3 个机位**：

```json
{"courId":1777567,"vodId":1618732,"vodTime":2879,"viewNum":1,
 "url":"https://dncvsvod.seu.edu.cn/storage-3/vod4/.../1789884000000-1789886880000.mp4?auth_key=<ts>-0-0-<md5>"}
```

- `url` 可直接下载（支持 Range，206 Partial Content）
- 挑 `vodTime` 最大的那个机位
- 直链带时效签名，抓下来就尽快下，放久了会失效

### 3.4 课件 OCR（白捡的宝贝）

```
GET /v1/course/ai/ppt?courseId=1777567
```

返回 `data.docList[]`：

```json
{"imageSeekTime": 45.4, "imageUrl": "https://...", "ocrText": "期末 60% 实验 10% ..."}
```

- 平台**自己做过幻灯片文字识别**，直接给了 OCR 文本，省掉自己做 OCR
- `imageSeekTime` 是视频时间点，可以据此定位"这页 PPT 讲在第几分钟"
- 有些课次是空数组——平台没识别，或者这节课根本没放 PPT

### 3.5 全校课程库检索

```
GET /v1/group_subject_vod_list/t-1?acteId=37&subjName=<课程名>&teacName=<教师名>
    &page.pageIndex=1&page.pageSize=200&page.orders%5B0%5D=&...
```

- 搜索参数是 **`subjName`**（课程名）和 **`teacName`**（教师名）
- `keyword` / `searchKey` / `teclName` 全部无效（会返回全量或 400）
- 中文必须 urlencode，否则返回 HTML 400 页
- 用来查"某门课到底有没有录像"——没有对应记录就是没录

### 3.6 其它见过但没用上的

| 端点 | 说明 |
|---|---|
| `/v1/tecl-ai-show-config/<teclId>` | 这门课开了哪些 AI 功能（转写/概要/思维导图） |
| `/v1/course/ai/transcript/optimize/tasks?courseId=` | 平台侧转写任务；返回空说明没做过 |
| `/v1/course/ai/textSummary/<courseId>` | AI 概要，本课程返回 null |
| `/v1/exportCourseVodSubtitle` | 导出字幕（需要平台已生成字幕） |

**重要**：`transcriptOptimizeTaskStatus=0` 意味着**平台没有自动转写**，
必须自己跑 ASR。别指望能直接下字幕。

## 四、快速自检

```bash
curl -s -H "Cookie: $(cat ~/SEU课堂/.cookies.txt)" \
     -H "Referer: https://cvs.seu.edu.cn/jy-application-resourcemanage-ui/" \
     "https://cvs.seu.edu.cn/jy-application-resourcemanage/v1/myself/curriculum?acteId=37&courBeginTime=2026-08-01%2000:00:00&courEndTime=2027-02-01%2000:00:00&page.pageIndex=1&page.pageSize=5" \
     | head -c 400
```

返回 200 + JSON 就是通的；返回 401/500「未登录」就重新 login。
