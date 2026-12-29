# Huawei Cloud Find Device

[![hacs_badge](https://img.shields.io/badge/HACS-Custom-orange.svg)](https://github.com/hacs/integration)
[![License](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

把华为云空间「查找设备」接入 Home Assistant：**点一个按钮，让设备立刻上报一次位置、电量与状态**，
找回设备时还能让它响铃；手表/手环/Tag/耳机还可停止响铃（手机无远程停止）。
**手机端不需要安装任何 App**，集成直接读取华为云返回的数据。

Trigger a Huawei Cloud *Find Device* query from Home Assistant — refresh a device's location,
battery and status on demand, or make the phone ring. **No app is needed on the phone** — the
integration reads everything from Huawei Cloud.

> 非官方集成，依赖华为云网页版，接口调整可能导致失效。请仅用于自己或已授权的家人设备。  
> Unofficial integration built on the Huawei Cloud web portal. It may break if Huawei
> changes it. Use it only for devices you own or are authorized to track.

<div align="center">
<table align="center">
  <tr>
    <td align="center" valign="middle">
      <img src="assets/screenshots/device-page.png" alt="HA 设备页：刷新/响铃按钮、电量、网络、定位与追踪器实体 / HA device entities" width="360">
    </td>
    <td align="center" valign="middle">
      <a href="assets/about/wechat-reward-2026-11.png"><img src="assets/about/wechat-reward-2026-11.png" alt="微信赞赏码 / WeChat reward QR code" width="180"></a>
      <br>
      <sub><strong>微信赞赏码</strong> · 如果这个项目帮到你<br>
      欢迎支持维护；完全自愿，不影响使用<br>
      WeChat support QR · voluntary tips</sub>
    </td>
  </tr>
</table>
</div>

---

## 中文说明

### 为什么需要它

**不需要在手机上安装 Home Assistant Companion App，也不依赖手机端任何 HA 组件。**
集成用 Cookie 直接请求华为云「查找设备」，自己生成 GPS `device_tracker`、电量、网络和定位状态实体；
只要设备在华为账号里（手机 / 手表 / 手环 / Tag / 耳机），就能被 HA 追踪。

最初的动机是：华为手机装了 Companion App 后，定位经常因省电策略延迟；在华为云网页点一次
「查找设备 → 定位」会唤醒手机侧定位服务，Companion App 往往也会跟着更新。集成把这步自动化成按钮，
并直接读取华为云返回的位置。所以 App 是**可选加分项**，不是前提：装了它，地图上会多一路 HA 自带的定位；
没装，本集成的追踪照样工作。

### 功能

**定位与追踪**

- **不需要手机端 App**：设备上无需安装 Home Assistant Companion App，也不依赖任何手机端 HA 组件；`device_tracker` 和传感器由集成从华为云生成（设备需在华为云「查找设备」里可见、能联网）；
- 一个「刷新全部设备信息」按钮 + 每台设备一个「刷新设备信息」按钮，自有设备和家人共享设备都支持；
- 定位传感器显示地址；配置了地址源后不再显示经纬度，反查失败时显示「地址解析失败」，坐标仍保留在属性里；
- 每台设备一个 GPS 追踪器，可绑定到 `person`，在原生地图显示；
- 电量、充电状态、上次定位状态各自独立成实体；
- 自有手机额外提供网络名、网络类型（Wi-Fi/移动网络）和信号格数（Wi-Fi 0–4、移动网络 0–5）传感器；手机号不落库、不建实体；
- 单次定位失败不会清空位置：沿用上次结果并标记为「过期」，HA 重启后也保留；
- HUAWEI Tag/物品没有独立联网，刷新不会把它像手机一样唤醒；位置由绑定手机或附近开启「查找网络」的华为设备发现后上报。查询拿不到新结果时，集成会回退读取设备列表里的最后已知位置，和 App 展示对齐；
- HA 设备页展示华为返回的型号、固件版本、序列号；接口不提供 MAC，不会伪造；
- 在界面上禁用的设备会被自动跳过，不再无谓唤醒；
- 配置完成后可随时在「配置」页面增删要跟踪的设备，被移除设备的实体与设备条目会自动清理。

**找回手机**

- 自有手机、手表、手环、HUAWEI Tag，以及带 `bell` 能力的耳机（如 FreeBuds Lipstick）各一个「响铃」按钮，触发最大音量警报，30 秒冷却，推送失败会自动重试一次；
- 手表、手环、Tag 和带 `bell` 的耳机另有「停止响铃」按钮，调用 `portalStopBellReq`，不占 30 秒冷却；**手机没有远程停止入口**，不建该按钮；
- 只对本账号自己的设备有效：家人共享的设备不支持。

**自动化与维护**

- 自动刷新间隔（新添加的账号默认 15 分钟），到点查询全部设备；
- 首次添加账号或新增设备时，没有本地缓存结果的设备会立即后台刷新一次，之后按自动刷新间隔执行；
- 地址反查支持多种来源，默认自动降级（华为 → 高德 → OSM）；切换来源后已有坐标立即重新解析，不会唤醒手机；
- 所有选项修改后立即生效，不需要重启或重载集成；
- 会话状态通过默认禁用的诊断实体查看：心跳、最近自动重登；失效时会弹通知引导重新授权；
- 集成详情页支持 HA 原生「下载诊断」：会话/设备/最近定位结果脱敏导出，方便报障；
- 可选：保存账号密码后，真实业务请求（刷新、定位、响铃）遇到 Cookie 失效时自动重登并写回新 Cookie；browserless 是无头登录的可选优先方式，服务不可用或停在华为 ID 选择时回退到内置登录（验证码/短信仍需人工）；配置页里这些项收在一个「自动重登（可选增强）」折叠分组；多账号下每个条目独立配置，写回前会校验 Cookie 归属，防止串号；
- 同一位置短时间内不会重复做地址反查。

**多账号**

- 可以添加多个华为账号，各自独立，设备、刷新、保活互不影响。

### 安装

**HACS（自定义仓库）**

1. HACS → 集成 → 右上角 ⋮ → 自定义存储库；
2. 地址填 `https://github.com/hotkong/ha-huawei-find-device`，类别选「Integration」；
3. 安装后重启 Home Assistant。

**手动**

把 `custom_components/huawei_find` 复制到 HA 配置目录的 `custom_components/` 下，重启。

要求：Home Assistant **2026.11+**（实测 2026.11.2），纯 Python，无额外依赖。

### 配置

1. 电脑浏览器登录 <https://cloud.huawei.com/>，打开「查找设备」并点一次定位；
2. 按 `F12` → **Network**，过滤 `locate`；
3. 右键任意请求 → **Copy → Copy request headers**，找到 `Cookie:` 那一行；
4. 回到 HA：设置 → 设备与服务 → 添加集成 → **Huawei Cloud Find Device**，粘贴 Cookie；
5. 勾选要跟踪的设备，提交。

<p align="center">
  <img width="617" height="411" alt="image" src="https://github.com/user-attachments/assets/d1d359b3-52f1-495a-9fdd-107270dbe2a0" />
</p>

> 必须从请求头复制：浏览器控制台里的 `document.cookie` 拿不到登录态的完整信息。

> 不想手动复制？添加集成时三选一：「华为账号密码」「扫码登录」「粘贴 Cookie」。
> 「扫码登录」用手机「华为账号」App 扫描集成里显示的二维码，在手机上确认；二维码约 30 秒有效，过期后再次提交即可换新码。
> 「华为账号密码」填写账号密码时，可以展开同一页的「高级选项」：保存账号密码用于后续自动重登（默认关闭）、填写华为 ID（仅手机号绑定多个账号时需要）、选配 browserless 地址。不保存时密码只用于本次登录。手机号绑定了多个华为 ID 且未填写华为 ID 时，会多一步让你选择。
> browserless 配置后优先用无头浏览器登录，服务不可达或停在华为 ID 选择页时再回退到内置登录；不配置就直接用内置登录。
> 重新授权时也是这三个入口。
>
> **账号登录的设备身份**：账号网关只给已注册的设备发完整会话。集成在首次登录时为这一个安装注册一个设备——
> 指纹里不带设备 id 时华为会分配一个新的；拿到的 id 存进条目，后续每次登录和重新授权都复用。
> 没有任何硬编码常量，也不在不同安装之间共用；万一华为不再认这个 id（或条目里的 id 损坏），
> 本次手动登录会自动重新注册一台设备并继续，不需要用户理解或勾选任何选项。
> 邮箱账号走同一套流程，但目前只在手机号账号上做过真机验证。
>
> **风险**：用账号登录可能让该账号在别处的会话失效（包括你正在用的浏览器）。华为可能要求二次验证码，
> 短时间内反复尝试会触发风控——集成在第三次之后会本地拒绝 15 分钟；如果华为那边仍然拒绝，请等更久而不是重试。
> 因此「账号密码登录」适合能接受这些代价的场景，要求绝对稳定时仍建议粘贴 Cookie。
>
> 认证失败时 HA 会提示重新验证，里面有三个入口：**华为账号密码** / **扫码登录** / **粘贴新 Cookie**；进入后按对应表单操作即可。也可以从过期通知或集成条目的重新验证入口进入。

> **让 Cookie 更耐用的实测经验**：用**无痕窗口**打开 <https://cloud.huawei.com/> 登录并提取 Cookie，
> **提取完尽快关闭无痕窗口**；之后不要在普通窗口再登录同一个华为账号，避免两边会话互相轮换、
> 把 HA 里的 Cookie 顶掉。配合 10–20 分钟的自动刷新，Cookie 通常能稳定使用很久。
> 关闭无痕窗口只是清掉本地 Cookie，不会主动登出服务端会话。

需要第二个账号时，重复第 1–5 步即可（详见下文「多账号」）。

### 实体与属性

实体 ID 会随界面语言、设备名、账号数量不同而不同，这里只列类型：

| 实体 | 说明 |
|---|---|
| `button.<account>_refresh_all_device_info` | 刷新全部设备信息（跳过已禁用设备；老装置仍为 `_refresh_all_locations`） |
| `button.<device>_refresh_device_info` | 单台设备刷新设备信息（老装置仍为 `_refresh_location`） |
| `button.<device>_ring` | 让设备响铃（手机/手表/手环/Tag/带 `bell` 的耳机；30 秒冷却） |
| `button.<device>_stop_ring` | 停止响铃（仅手表/手环、Tag、带 `bell` 的耳机；手机无此项） |
| `sensor.<device>_last_location` | 状态 = 地址；未配置地址源时才是 `纬度, 经度` |
| `sensor.<device>_battery` | 电量（诊断类）；耳机为“最低电量”，取各组件最低值；Tag 同样可用 |
| `sensor.<device>_left_earbud_battery` | 左耳电量（仅耳机；属性 `reported_at`、`stale`、`connect_type`） |
| `sensor.<device>_right_earbud_battery` | 右耳电量（仅耳机） |
| `sensor.<device>_charging_case_battery` | 充电盒电量（仅耳机且设备上报过充电盒；未上报时为 `unknown`） |
| `binary_sensor.<device>_charging` | 充电状态（仅手机；手表/手环无此实体） |
| `sensor.<device>_network` | 网络名（Wi-Fi SSID 或移动网络名；仅自有手机） |
| `sensor.<device>_network_type` | 网络类型：Wi-Fi / 移动网络（仅自有手机） |
| `sensor.<device>_network_signal` | 信号格数（Wi-Fi 0–4、移动网络 0–5；仅自有手机；属性含最大值与 stale） |
| `sensor.<device>_last_locate_status` | 上次定位状态：成功 / 过期 / 未知（诊断类） |
| `binary_sensor.<account>_heartbeat` | 会话心跳（诊断类，默认禁用；属性 `last_heartbeat`、`heartbeat_failures`） |
| `sensor.<account>_last_auto_login` | 最近自动重登（诊断类，默认禁用；状态为时间戳，属性 `method`、`last_login_error`、`reauth_requested`） |
| `device_tracker.<device>` | GPS 追踪器，可绑定 `person` |
| 服务 `huawei_find.refresh` | 不传 `device_id` 时刷新全部设备；传 HA 设备 ID 只刷新该设备；等请求完成才返回 |
| 服务 `huawei_find.set_cookie` | 直接更新会话 Cookie，无需操作界面（多账号时从账号下拉选择） |
| 服务 `huawei_find.refresh_cookie` | 用已保存的账号密码通过 browserless 登录 → 校验新 Cookie → 成功才写回；返回长度/账号尾号/设备数，失败带原因 |

「刷新全部设备信息」按钮的属性只保留动作相关：设备数、启用中的设备数、正在刷新的设备、各设备最近状态。会话和登录诊断已拆成上面的诊断实体。

定位传感器的属性：`latitude`、`longitude`、`accuracy`、`coordinate_system`、`address`、`address_stale`、`device_time`、`result_time`、`result_age`、`result_stale`、`located_at`、`last_attempt`、`status`、`last_error`。`result_age` 是云端结果距今的秒数，超过 1 小时或云端未确认本次完成时 `result_stale=true`；此时坐标仍保留（最后已知位置），但 `located_at` 不刷新、也不会用旧坐标改写地址。电池属性里的 `reported_at`/`stale` 用来判断电量是否为云端缓存的旧值（`exeResult` 非 `0` 或超过 6 小时）。

### 配置项

设置 → 设备与服务 → Huawei Cloud Find Device → **配置**：

| 选项 | 说明 |
|---|---|
| 地址来源 | `Auto`（推荐，华为 → 高德 → OSM 依次降级）/ `Huawei Map`（免 Key）/ `AMap / Gaode`（需 [高德开放平台](https://lbs.amap.com/) Key）/ `OpenStreetMap`（免 Key）/ `Disabled`（只用坐标） |
| 高德 Key | 仅选择高德时需要 |
| 自动刷新间隔 | 分钟，`0` = 关闭；**默认 15**；最大 720 |
| 保存账号密码 | 默认关闭；开启后才允许自动重登，账号密码**明文保存在 HA `.storage`**；关闭并提交会删除已保存的密码 |
| 华为账号 / 密码 | 开启保存后填写，用于自动重登，也会用于 browserless 登录 |
| 无头浏览器地址 | 可选，如 `http://192.168.1.100:3000`（browserless v2，`/pressure` 可访问）；填写后优先使用，服务不可用或需要选择华为 ID 时回退内置登录 |
| Browserless 令牌 | 可选，实例启用 token 时填写 |

> **建议把自动刷新间隔设为 10–20 分钟，不要超过 20 分钟。**  
> 华为云会话会因长时间没有新请求而失效，间隔过大时更容易掉线；失效后需要重新粘贴 Cookie。

修改选项后立即生效，不会让实体短暂变成不可用。

### 自动化示例

```yaml
alias: 华为云定位定时刷新
triggers:
  - trigger: time_pattern
    minutes: /15
conditions:
  - condition: time
    after: "06:00:00"
    before: "22:30:00"
actions:
  - action: button.press
    target:
      entity_id: button.huawei_cloud_find_device_refresh_all_device_info
mode: single
```

实体 ID 请以你系统里的实际值为准；配置了多个账号时，后添加的条目实体 ID 会带 `_2`、`_3` 后缀。

若使用这条自动化，请把集成里的自动刷新间隔设为 `0`（新添加的账号默认是 15），否则会重复唤醒手机。

### 禁用 vs 隐藏

- **禁用**设备/实体：不再加载，且「刷新全部设备信息」会跳过它，不产生请求；
- **隐藏**：只是不在仪表盘显示，仍然正常刷新。

### 多账号

1. 再执行一次「设置 → 设备与服务 → 添加集成 → Huawei Cloud Find Device」；
2. 粘贴另一个账号的 Cookie；
3. 勾选要跟踪的设备（列表里会标注 `own` / `shared`，多账号时建议只选需要的那几台，避免重复实体）。

账号之间完全独立，配置条目名称会带账号尾号以便区分（如 `华为云 (1234)`）；从旧版 V1 升级时，旧标题会通过 v1→v2 迁移改为新格式。

调用 `huawei_find.set_cookie` 时，如果配置了多个账号，需要额外指定目标账号，避免写错。

<a id="auto-relogin"></a>
### 自动重登（可选）

Cookie 仍是主认证。自动重登由真实业务请求触发：刷新、定位、响铃或 `refresh` 服务遇到认证失效时，使用已保存的账号密码重新登录。

1. 在配置里开启「保存账号密码」，填写华为账号/密码（明文保存在 HA `.storage`，请评估风险）；
2. 可选：填 browserless 地址（实例启用 token 时再填 token）。填写后优先用 browserless，服务不可达或停在华为 ID 选择页时回退到内置登录；没有配置则直接用内置登录；
3. 首次尝试浏览器登录失败且不是服务不可用、也不是需要选择华为 ID（例如密码错误、验证码/安全验证、风控）时，不会再尝试内置登录，避免多消耗登录次数；
4. 自动重登失败后（包括两种方式都失败），本条目进入“等待重新授权”状态，不再自动重试；手动重新认证、修改保存的凭据，或后续请求证明会话已经恢复后，才重新允许自动重登；
5. 遇到图形/短信验证码仍需人工重新认证。

**心跳只负责保活和检测会话状态，不触发重新登录。** 关闭自动刷新（`scan_interval=0`）时没有定时业务请求，自动重登只会在你手动刷新、调用服务或自动化脚本发起请求时发生。成功后写回新 Cookie，并清掉通知与残留的“重新验证”流程。

**验证自动重登：** 20 分钟以内的自动刷新通常会让会话保持活跃，因此不容易自然观察到过期。如需验证，可临时把自动刷新间隔设为 30 分钟，让 Cookie 在两次刷新之间过期；下一次真实刷新会触发自动重登。验证后建议改回 10–20 分钟。间隔越长，重登次数、登录尝试和触发验证码的概率越高。诊断传感器默认禁用，先在实体设置里启用 `sensor.<account>_last_auto_login`，再配合 `node tools/hf-auto-login.js` 查看成功时间与 `method`。

### 会话与重新授权

- 华为云会话会过期，**具体期限不固定**，取决于华为侧的策略和你的使用频率；
- 集成会自动保持会话活跃；真实业务请求发现会话失效时会弹通知，点「重新验证」重新登录或粘贴新 Cookie 即可；
- 心跳每 5 分钟检测一次会话；它会记录失效但不会主动发起登录，自动重登仍只在真实业务请求遇到认证失效时触发；
- 启用心跳/自动重登诊断实体后，可以看到会话是否正常、最近一次自动重登时间及方式；
- 不再按 Cookie 使用天数弹提前提醒；只有真实认证失败时才会提示重新授权；
- 也可以用 `huawei_find.set_cookie` 服务直接更新，不必进入界面。

### 已知限制

- **手机必须开启定位功能**：华为手机的系统「位置信息」或「查找设备」定位开关关闭时，云端拿不到坐标，
  集成会显示不可用/无坐标；请先在手机设置里打开定位服务及华为「查找设备」的定位权限；
- 响铃支持本账号自己的手机/手表/手环，以及带 `bell` 能力的耳机（如 FreeBuds Lipstick）；家人共享的设备不支持；
- 手表/手环也能定位，但需要设备在线；离线时查询会返回「设备不活跃」；
- **HUAWEI Tag/物品不会像手机那样被刷新唤醒**：它本身不联网，位置只能在绑定手机或周围开启「查找网络」的华为设备发现它时更新；没有新上报时显示云端最后一次位置（查询无结果时回退设备列表的最后已知结果），所以可能比当前时间旧；
- 返回的坐标可能是云端缓存（例如设备离线时返回的上一次定位）；
- 地址反查依赖第三方服务，偶发超时会沿用上次地址并标记为已过期；
- 华为云会话失效后默认需手动更新 Cookie；开启「保存账号密码」后，才会在下一次真实业务请求遇到失效时自动恢复，遇到验证码/短信仍需人工；
- 开启保存会把华为账号密码明文存进 HA 的 `.storage`，请自行评估风险；
- 关闭自动刷新（`scan_interval=0`）时没有定时业务请求，自动重登不会在后台自行发生；需要由手动刷新或自动化脚本发起请求。

### Roadmap

- [x] 按钮触发 / 定位传感器 / GPS 追踪器
- [x] 地址反查（自动降级：华为 → 高德 → OSM）
- [x] 自动刷新间隔
- [x] 失败保留最后坐标、跳过禁用设备
- [x] 会话保活、失效提醒
- [x] 响铃按钮（自有手机/手表/手环 + 带 `bell` 能力的耳机）
- [x] 多账号支持
- [x] 选项即时生效、切换地址源立即重新解析
- [ ] 自动刷新的时间窗（晚间不查询）
- [ ] 设备列表热更新（不重载集成）
- [x] 诊断信息导出（自动脱敏）

---

## English

### Why

**You don't need the HA Companion app — or any HA agent — on the phone.** The integration
queries Huawei Cloud *Find Device* with a cookie and creates its own GPS `device_tracker`,
battery, network and locate-status entities; any device in the Huawei account (phone, watch,
band, Tag, earbuds) can be tracked.

The original motivation: with the Companion app installed, Huawei's battery management often
makes its location reports stale; tapping *Find Device → Locate* on the portal wakes the
phone's location service, and the Companion app usually refreshes too. This integration
automates that tap and reads the position from Huawei Cloud. The app is an optional bonus,
not a prerequisite: with it you get a second, HA-native position; without it the tracker
still works.

### Features

**Location and tracking**

- **No phone-side app required** — entities and the tracker come from Huawei Cloud; the Companion app is optional;
- One "refresh all device info" button plus a per-device "refresh device info" button (own and shared devices);
- Address sensor (coordinates only when no address source is configured);
- GPS `device_tracker` per device, ready to attach to a `person`;
- Separate battery, charging and last-locate-status entities; earbuds report left bud, right bud and charging case batteries separately, plus a lowest-battery aggregate;
- Own phones also expose the network name (Wi-Fi SSID or mobile network), the network type and signal bars (Wi-Fi 0–4, mobile 0–5); the phone number is never stored;
- The device page shows the model, firmware version and serial number reported by Huawei (the API has no MAC, so none is invented);
- Failed lookups keep the last known position (marked stale), and results survive restarts;
- HUAWEI Tag / find-my-item trackers have no connectivity of their own, so a refresh cannot wake them like a phone; their position is reported only when the paired phone or a nearby Huawei device with Find Network discovers them. When the Tag query returns no new result, the integration falls back to the device list's last known position to match the app;
- Devices disabled in the UI are skipped automatically;
- Tracked devices can be added or removed later from the Options page, with entities and device entries cleaned up.

**Finding a phone**

- A "ring device" button per own phone, watch, band, HUAWEI Tag or `bell`-capable earbuds (max-volume alarm, 30 s cooldown, one automatic retry);
- Watches, bands, Tags and `bell` earbuds also get a "stop ringing" button; the web portal offers no remote stop for phones, so none is created;
- Own devices only — family-shared devices are not supported.

**Automation and maintenance**

- Optional auto refresh interval;
- Devices without a cached result (first add or newly selected devices) are refreshed once in
  the background; the regular interval starts afterwards;
- Address lookup with automatic fallback (Huawei → AMap → OSM); switching sources re-resolves
  known coordinates immediately without waking the phone;
- Option changes apply instantly, no restart or reload;
- Session status visible on disabled-by-default diagnostic entities (session heartbeat and last automatic re-login), with a re-auth notification when it expires;
- Native "Download diagnostics" on the integration page: a redacted export of the session, devices and recent lookup results;
- Optional: after saving the account and password, a real request (refresh, locate, ring) that finds an expired cookie can sign in again and write back a fresh cookie. browserless is an optional preferred engine, with the native account login as fallback when the service is unreachable or browserless stops at a Huawei ID chooser (verification codes still need manual action);
- Repeated lookups of the same position are not re-resolved.

**Multiple accounts**

- Add several Huawei accounts; devices, refreshes and session handling stay isolated.

### Installation

HACS → Integrations → ⋮ → Custom repositories → add this repo URL, category
*Integration*. Or copy `custom_components/huawei_find` into your HA config and restart.

Requirements: Home Assistant **2026.11+** (tested on 2026.11.2), no extra dependencies.

### Configuration

Copy the `Cookie` request header (DevTools → Network → any find-device request) and paste
it into the integration setup, then pick the devices to track. Repeat for a second account.

Don't want to copy it by hand? Setup offers three sign-in paths: the Huawei account and
password, a QR code scanned with the Huawei ID app, or pasting a `Cookie`. The account form
has an expandable "Advanced options" section on the same page for the optional Huawei ID,
the save switch, and an optional browserless endpoint. Saving is off by default; without it
the password is used only for that login and is **not written to the entry**. When a
browserless endpoint is configured it is tried before the native login, with the native
login as the fallback when the service is unreachable or browserless stops at a Huawei ID
chooser. Re-authentication offers the same
three paths. Account
login may invalidate other sessions of that account and can trigger a verification code, and
repeated attempts are rate-limited locally after three failures; paste a cookie if you need
maximum stability. The device identity used for account login is registered once per
installation and reused afterwards — if Huawei stops accepting it, the next manual login
re-registers automatically.

> **Tip for a longer-lived cookie (tested)**: sign in from a **private/incognito window**,
> copy the `Cookie` header, then **close the incognito window right away**. Don't sign into
> the same Huawei account in a normal window afterwards — the two sessions rotate each
> other's cookies and can invalidate the one HA is using. With a 10–20 minute refresh
> interval the cookie usually stays valid for a long time.

### Entities

`button.*_refresh_all_device_info`, `button.*_refresh_device_info` (older installs keep `_refresh_all_locations` / `_refresh_location`), `button.*_ring`, `button.*_stop_ring`
(watches/bands/Tags and `bell` earbuds only), `sensor.*_last_location`, `sensor.*_battery`,
earbud battery sensors per component, `sensor.*_network*` (own phones only),
`binary_sensor.*_charging` (phones only), `sensor.*_last_locate_status`, `device_tracker.*`,
`binary_sensor.*_heartbeat` and `sensor.*_last_auto_login` (account-level, diagnostic and
disabled by default),
plus the `huawei_find.refresh`, `huawei_find.set_cookie` and `huawei_find.refresh_cookie` services.

### Recommended settings

Set the auto refresh interval to **10–20 minutes, not more than 20**. The Huawei Cloud
session can expire when no new requests are made for a long time, so a longer interval
makes it more likely to lose the session (and require pasting a new cookie).

With an interval of 20 minutes or less the session usually stays alive, so automatic
re-login rarely runs naturally. To verify it deliberately, temporarily set **30 minutes**:
the next real refresh should find the expired session and re-login. Return to 10–20 minutes
after testing; longer intervals mean more re-logins, more sign-in attempts and a higher
chance of hitting a verification challenge. Enable `sensor.<account>_last_auto_login`
(disabled by default) and use `node tools/hf-auto-login.js` to see the success time and
`method`.

### Known limitations

- **Location services must be enabled on the phone**: if the system location switch (or Huawei
  "Find Device" location permission) is off, Huawei Cloud cannot obtain a fix and the integration
  reports unavailable/no coordinates. Enable location services and permissions on the phone first;
- Ringing only works for your own phones, watches, bands, Tags and `bell` earbuds, not for shared ones;
- Watches/bands can be located too when online; offline ones report "device inactive";
- **HUAWEI Tag / find-my-item trackers cannot be woken by a refresh**: they have no connectivity of their own, so their position is reported only when the paired phone or a nearby Huawei device with Find Network discovers them. Without a new report the integration shows the last cloud-known position (falling back to the device list's last result when the Tag query returns none), which may be older than the current time;
- Returned coordinates may come from Huawei's cache (e.g. the last known fix while the device is offline);
- Address lookup is best effort and falls back to the previous address;
- Session lifetime is not fixed; without saving the account and password for automatic
  re-login you must refresh the session manually when it expires;
- Saving the account stores the Huawei password in plain text in HA's `.storage` — opt in
  only if you accept that;
- Automatic re-login runs only when a real request discovers the expired session. With
  `scan_interval=0` there are no scheduled requests, so recovery happens when you or an
  automation trigger a refresh. After a failed attempt automatic re-login stops until you
  re-authenticate, change the saved credentials, or a later successful request proves the
  session is valid again.

## License

[MIT](LICENSE)
