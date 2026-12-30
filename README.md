# wechat-html-draft

把已经排好版的公众号 HTML 推进微信草稿箱。脚本会按正文里的原位置上传本地图片，替换成微信图床地址，再创建草稿。默认只进草稿箱，发布仍在公众号后台手动完成。

适合这类稿件：本地已经生成了带行内样式的 `*_公众号排版.html`，图片还在 `images/` 目录里。

## 它解决什么问题

浏览器把本地 HTML 复制进公众号后台时，带不走硬盘上的图片。过去只能对照图注，把图一张张拖回对应位置。

这个工具改走微信官方接口：

1. 读取 `#wechat-content` 正文
2. 按出现顺序找到本地 `<img>`
3. 超过 1MB 或不是 jpg/png 的图，先压到合规
4. 调用 `media/uploadimg` 上传正文图
5. 调用永久素材接口上传封面
6. 调用 `draft/add` 写入草稿箱
7. 回读草稿，核对图片数量

## 准备

1. 个人号先完成实名，企业号先完成微信认证。未完成时无法启用 AppSecret。可到 [微信公众平台](https://mp.weixin.qq.com/) 核对。
2. 打开 [微信开发者平台](https://developers.weixin.qq.com/platform/)，进入「我的业务 → 公众号 → 基础信息 → 开发密钥」，复制 `AppID`，启用或重置 `AppSecret`。逐步说明见 [启用 AppSecret](https://developers.weixin.qq.com/doc/oplatform/developers/product/subscription_service/appid.html)。
3. 在同一页把运行脚本这台机器的公网 IP 加进 API IP 白名单。规则见 [IP 白名单说明](https://developers.weixin.qq.com/doc/oplatform/developers/basic_func/ip_whitelist.html)。
4. 克隆仓库并安装依赖（需要 Python 3.9 或更高版本）：

```bash
git clone https://github.com/yuanzhengze/wechat-html-draft.git
cd wechat-html-draft
python3 -m pip install -r requirements.txt
```

5. 在图形界面里填写凭证，或在本目录创建 `.env`（不要提交到 git）：

```bash
WECHAT_APP_ID=wx你的AppID
WECHAT_APP_SECRET=你的AppSecret
```

也可以放到 `~/.wechat-html-draft/.env`。

## 图形界面

macOS 可直接双击 `启动草稿台.command`，或执行：

```bash
python3 wechat_html_draft.py gui
```

启动后会自动打开浏览器，进入本地草稿台。界面顶部会给出开发者平台、白名单和公众号后台的入口，并显示本机公网 IP，方便复制后加进白名单。你可以选稿、改标题摘要、检查接口、先做本地 dry-run，再写入草稿箱。写入成功后，会再自动打开微信预览页或公众号后台。

界面会自动列出当前目录、工具目录、上一级目录及上一级的 `公众号推文/` 里以 `排版.html` 结尾的文件。其他 HTML 点「选文件」打开。macOS 会弹出系统文件选择框，其他系统改为粘贴文件路径。

## 命令行

先体检：

```bash
python3 wechat_html_draft.py doctor
python3 wechat_html_draft.py doctor "/path/to/01_第一篇_公众号排版.html"
```

不调用微信、只检查稿件并压缩图片：

```bash
python3 wechat_html_draft.py draft "/path/to/01_第一篇_公众号排版.html" --dry-run
```

确认无误后写入草稿箱：

```bash
python3 wechat_html_draft.py draft "/path/to/01_第一篇_公众号排版.html" \
  --title "短标题" \
  --digest "120 字内摘要" \
  --cover "/path/to/images/cover.png"
```

常用参数：

| 参数 | 说明 |
|---|---|
| `--title` | 默认读取页面里的 `.article-title-preview` |
| `--digest` | 默认截取正文前 120 字 |
| `--cover` | 默认在 `images/` 里找文件名含 `cover` 或 `900x383` 的图片。稿件名带 `01_`、`第一篇`、`上篇` 这类编号时，只匹配编号相同的封面 |
| `--author` | 作者，最多 16 字 |
| `--dry-run` | 只做本地检查和压图 |
| `--open-comment` | 打开评论 |

推送成功后，打开 [微信公众平台](https://mp.weixin.qq.com) → 内容管理 → 草稿箱，预览确认后手动发布。

## 限制

- 正文图必须是 jpg/png，且小于 1MB。脚本会自动压缩超限图片，原图不会被改写。
- 封面走永久素材，上限 10MB。
- 官方文档写明草稿正文少于 2 万字符、标题不超过 32 字。行内样式 HTML 很容易超过 2 万字符。脚本会提示，仍会提交，并以微信实际返回为准。
- 未认证号通常可以写草稿，群发接口可能不可用。本工具不调用群发。
- 家庭宽带公网 IP 可能会变。`doctor` 报 `40164` 时，把新 IP 加回白名单即可。

## 安全

- `AppSecret` 只放本机 `.env` 或环境变量。
- token 缓存在 `~/.wechat-html-draft/cache/`，权限为仅本人可读写。
- 脚本不保存公众号登录 Cookie，也不操作群发。
- 图形界面默认只监听 `127.0.0.1`，并拒绝其他网站发来的请求。界面没有登录保护，请不要用 `--host` 把它暴露到局域网或公网。

## 测试

```bash
python3 -m unittest tests/test_local.py
```

## License

MIT
