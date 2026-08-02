# XUnity 实时翻译器

[English README](../README.md)

面向 `XUnity.AutoTranslator` 的实时翻译端点和本地配置器。端点按单句发送
请求，支持 Qwen-MT、DeepSeek Chat Completions、术语约束、重试、并发控制和
翻译缓存对齐。

## 界面截图

截图使用虚构的 `Example RPG` 数据。

![运行概览](screenshots/overview.png)

![模型接口](screenshots/models.png)

![术语工作台](screenshots/glossary.png)

## 功能

- 唯一 endpoint ID：`RealtimeTranslate`。
- Qwen-MT 原生请求，使用 `terms` 和 `tm_list` 传递术语与翻译记忆。
- 专用 DeepSeek Chat Completions 提供商，支持 JSON 输出，并为实时短请求关闭 thinking。
- 支持角色、地点、物品、组织、头衔、技能和设定术语。
- 并发数支持 1 到 1024，带有限重试和连续错误上限。
- 术语表原子热重载，不阻塞正在执行的翻译。
- 配置器支持从 TXT 提取术语，并对已有翻译缓存进行可审核的术语对齐。

## 安装

先为目标游戏安装 `XUnity.AutoTranslator`。从
[最新 Release](https://github.com/Insouciant21/XUnity.RealtimeTranslator/releases/latest)
下载 `XUnity.RealtimeTranslator.dll` 和 `FuzzySharp.dll`，复制到：

```text
<游戏目录>/<游戏名>_Data/Managed/Translators/
```

端点由 XUnity.AutoTranslator 加载，并使用游戏 `Managed` 目录中的：

- `XUnity.AutoTranslator.Plugin.Core.dll`
- `Newtonsoft.Json.dll`

## 使用方法

仓库放在游戏旁边时，可以从仓库根目录启动配置器：

```powershell
.\LaunchConfigurator.cmd
```

仓库和游戏目录分开时使用：

```powershell
pyw -3 .\XUnity.RealtimeTranslator.Configurator\configurator.py `
  --game-root 'C:\Games\ExampleRPG'
```

使用 `--no-browser` 只输出本地地址，不自动打开浏览器。默认端口是
`17873`，可以使用 `--port` 修改。

配置器可以修改 `RealtimeTranslate` 端点，并在 Qwen-MT 与 DeepSeek 之间切换。
保存后重启游戏，让 XUnity 重新加载端点配置。

Qwen-MT 最小配置：

```ini
[Service]
Endpoint=RealtimeTranslate

[RealtimeTranslator]
Provider=QwenMT
MaxConcurrency=4
MaxRetries=10
MaxTermsPerRequest=64
UseTerminology=True

[QwenMT]
APIKey=YOUR_QWEN_API_KEY
Model=qwen-mt-flash
BaseUrl=https://dashscope.aliyuncs.com/compatible-mode/v1
```

使用 DeepSeek 时，将 `Provider` 改为 `DeepSeekV4`，并在 `[DeepSeekV4]` 中
配置 `APIKey`、`BaseUrl` 和 `Model`。

### 术语表

默认术语表路径是 `AutoTranslator/QwenMTTerminology.json`。文件可以直接是
JSON 数组，也可以是包含 `terms` 数组的对象：

```json
[
  {
    "source": "アステリア",
    "target": "阿斯特莉亚",
    "category": "character",
    "enabled": true
  }
]
```

将需要稳定译名的角色、地点和物品加入术语表。配置器可以从 TXT 提取候选
术语，也可以使用启用的术语目标检查已有缓存译文。

## 编译

### 翻译 DLL

使用 .NET SDK，并将 `XUnityReferencesDir` 指向游戏的 `*_Data/Managed` 目录：

```powershell
$managed = 'C:\Games\ExampleRPG\ExampleRPG_Data\Managed'
dotnet build '.\XUnity.RealtimeTranslator\XUnity.RealtimeTranslator.csproj' `
  -c Release "-p:XUnityReferencesDir=$managed"
```

输出文件为：

```text
XUnity.RealtimeTranslator/bin/Release/net472/XUnity.RealtimeTranslator.dll
XUnity.RealtimeTranslator/bin/Release/net472/FuzzySharp.dll
```

### 配置器前端

配置器运行时需要 Python 3。前端构建需要 Node.js 和 pnpm：

```powershell
pnpm --dir '.\XUnity.RealtimeTranslator.Configurator\frontend' install
pnpm --dir '.\XUnity.RealtimeTranslator.Configurator\frontend' build
```

生产文件会写入 `XUnity.RealtimeTranslator.Configurator/web`，由
`configurator.py` 提供服务。

### 检查

```powershell
py -3 -m unittest discover `
  -s '.\XUnity.RealtimeTranslator.Configurator\tests' -v
pnpm --dir '.\XUnity.RealtimeTranslator.Configurator\frontend' ui-check
```

`ui-check` 需要已经运行的配置器、Microsoft Edge 和测试游戏目录。

## 仓库结构

```text
XUnity.RealtimeTranslator/
  *.cs                         C# 翻译端点和运行时辅助类
  XUnity.RealtimeTranslator.csproj
XUnity.RealtimeTranslator.Configurator/
  configurator.py              本地 HTTP bridge 和 CLI
  translator_config.py         配置和术语表状态
  frontend/                    React/Vite 源码
  web/                         前端生产构建
LaunchConfigurator.cmd   Windows 启动器
docs/zh.md                     中文文档
docs/screenshots/              README 截图
```

## 参考

- [XUnity.AutoTranslator](https://github.com/bbepis/XUnity.AutoTranslator)
- [Alibaba Cloud Qwen-MT](https://help.aliyun.com/en/model-studio/machine-translation)
- [DeepSeek API](https://api-docs.deepseek.com/)
