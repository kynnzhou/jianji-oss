[CmdletBinding()]
param(
    [ValidateSet('', 'StartService', 'StopService', 'RestartService', 'EnableWatchdog', 'DisableWatchdog', 'StopBoth', 'CheckNow')]
    [string]$Action = '',
    [switch]$SelfTest,
    [switch]$UiSmokeTest
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

$script:AppDir = Split-Path -Parent $PSScriptRoot
$script:ProgramPath = Join-Path $script:AppDir 'jianji.exe'
$script:ConfigPath = Join-Path $script:AppDir 'config.yaml'
$script:DataDir = Join-Path $script:AppDir 'data'
$script:StatusPath = Join-Path $script:DataDir 'watchdog-status.json'
$script:WatchdogLog = Join-Path $script:DataDir 'watchdog.log'
$script:ServerLog = Join-Path $script:DataDir 'server.log'
$script:StartTask = 'JianjiStart'
$script:WatchdogTask = 'JianjiWatchdog'
$script:PowerShellExe = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'

function Test-IsAdministrator {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = [Security.Principal.WindowsPrincipal]::new($identity)
    return $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

# 注意：本函数与 tools/jianji-watchdog.ps1 的 Get-JianjiPort 为镜像实现
#（安装器各自分发脚本、无共享模块），改动两边要同步。
function Get-JianjiPort {
    if (Test-Path -LiteralPath $script:ConfigPath -PathType Leaf) {
        $match = Select-String -LiteralPath $script:ConfigPath -Pattern '^\s*port\s*:\s*([0-9]+)' | Select-Object -First 1
        if ($match) {
            $value = [int]$match.Matches[0].Groups[1].Value
            if ($value -ge 1 -and $value -le 65535) { return $value }
        }
    }
    return 8008
}

function Test-JianjiHealth {
    $port = Get-JianjiPort
    try {
        $response = Invoke-WebRequest -UseBasicParsing -Uri "http://127.0.0.1:$port/api/health" -TimeoutSec 3
        return [int]$response.StatusCode -eq 200
    } catch {
        return $false
    }
}

function Invoke-ScheduledTaskCommand([string[]]$Arguments, [switch]$AllowFailure) {
    & (Join-Path $env:SystemRoot 'System32\schtasks.exe') @Arguments *> $null
    $code = $LASTEXITCODE
    if (-not $AllowFailure -and $code -ne 0) {
        throw "计划任务操作失败：schtasks $($Arguments -join ' ')（退出码 $code）"
    }
    return $code
}

function Stop-JianjiService {
    Invoke-ScheduledTaskCommand @('/End', '/TN', $script:StartTask) -AllowFailure | Out-Null
    Get-Process -Name 'jianji' -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
    for ($attempt = 0; $attempt -lt 12; $attempt++) {
        if (-not (Get-Process -Name 'jianji' -ErrorAction SilentlyContinue)) { return }
        Start-Sleep -Milliseconds 250
    }
    throw '无法停止 jianji.exe，请在任务管理器结束该进程后重试。'
}

function Start-JianjiService {
    if (-not (Test-Path -LiteralPath $script:ProgramPath -PathType Leaf)) {
        throw "找不到程序文件：$script:ProgramPath"
    }
    if (Test-JianjiHealth) { return }
    $code = Invoke-ScheduledTaskCommand @('/Run', '/TN', $script:StartTask) -AllowFailure
    if ($code -ne 0) {
        Start-Process -FilePath $script:ProgramPath -WorkingDirectory $script:AppDir -WindowStyle Hidden
    }
    for ($attempt = 0; $attempt -lt 30; $attempt++) {
        Start-Sleep -Milliseconds 500
        if (Test-JianjiHealth) { return }
    }
    throw "服务已请求启动，但端口 $(Get-JianjiPort) 在 15 秒内未通过健康检查。"
}

function Enable-JianjiWatchdog {
    Invoke-ScheduledTaskCommand @('/Change', '/TN', $script:WatchdogTask, '/ENABLE') | Out-Null
    Invoke-ScheduledTaskCommand @('/Run', '/TN', $script:WatchdogTask) -AllowFailure | Out-Null
}

function Disable-JianjiWatchdog {
    Invoke-ScheduledTaskCommand @('/Change', '/TN', $script:WatchdogTask, '/DISABLE') -AllowFailure | Out-Null
    Invoke-ScheduledTaskCommand @('/End', '/TN', $script:WatchdogTask) -AllowFailure | Out-Null
}

function Invoke-ControlAction([string]$Name) {
    switch ($Name) {
        'StartService' { Start-JianjiService }
        'StopService' { Stop-JianjiService }
        'RestartService' { Stop-JianjiService; Start-JianjiService }
        'EnableWatchdog' { Enable-JianjiWatchdog }
        'DisableWatchdog' { Disable-JianjiWatchdog }
        'StopBoth' { Disable-JianjiWatchdog; Stop-JianjiService }
        'CheckNow' { Invoke-ScheduledTaskCommand @('/Run', '/TN', $script:WatchdogTask) | Out-Null }
        default { throw "未知操作：$Name" }
    }
}

if ($SelfTest) {
    foreach ($required in @($script:PowerShellExe, (Join-Path $PSScriptRoot 'jianji-watchdog.ps1'))) {
        if (-not (Test-Path -LiteralPath $required -PathType Leaf)) { throw "缺少文件：$required" }
    }
    $port = Get-JianjiPort
    if ($port -lt 1 -or $port -gt 65535) { throw '端口解析失败' }
    Write-Output "SELFTEST_OK port=$port"
    exit 0
}

if ($Action) {
    if (-not (Test-IsAdministrator)) {
        # R6 审计 P2：本脚本 $ErrorActionPreference='Stop'，Write-Error 会先抛终止错误，
        # exit 5 是死代码（CLI 直调非提权时退出码 1 而非约定的 5）。改走 Console.Error 直写。
        [Console]::Error.WriteLine('服务控制操作需要管理员权限。')
        exit 5
    }
    try {
        Invoke-ControlAction $Action
        exit 0
    } catch {
        try {
            New-Item -ItemType Directory -Path $script:DataDir -Force | Out-Null
            Add-Content -LiteralPath (Join-Path $script:DataDir 'service-manager.log') -Encoding UTF8 `
                -Value "[$((Get-Date).ToString('yyyy-MM-dd HH:mm:ss'))] $Action 失败：$($_.Exception.Message)"
        } catch {}
        Write-Error $_.Exception.Message
        exit 1
    }
}

Add-Type -AssemblyName PresentationFramework, PresentationCore, WindowsBase

[xml]$xaml = @'
<Window xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation"
        xmlns:x="http://schemas.microsoft.com/winfx/2006/xaml"
        Title="简记服务管理" Width="820" Height="650" MinWidth="720" MinHeight="580"
        WindowStartupLocation="CenterScreen" Background="#F1F5F4" FontFamily="Microsoft YaHei UI" Foreground="#142E40">
  <Window.Resources>
    <Style TargetType="Button">
      <Setter Property="Padding" Value="16,9"/><Setter Property="Margin" Value="0,0,9,0"/>
      <Setter Property="Background" Value="White"/><Setter Property="BorderBrush" Value="#CEDBDB"/>
      <Setter Property="BorderThickness" Value="1"/><Setter Property="Cursor" Value="Hand"/>
    </Style>
    <Style x:Key="PrimaryButton" TargetType="Button" BasedOn="{StaticResource {x:Type Button}}">
      <Setter Property="Background" Value="#105775"/><Setter Property="Foreground" Value="White"/>
      <Setter Property="BorderBrush" Value="#105775"/><Setter Property="FontWeight" Value="SemiBold"/>
    </Style>
    <Style x:Key="Card" TargetType="Border">
      <Setter Property="Background" Value="White"/><Setter Property="BorderBrush" Value="#CEDBDB"/>
      <Setter Property="BorderThickness" Value="1"/><Setter Property="CornerRadius" Value="14"/>
      <Setter Property="Padding" Value="18"/>
    </Style>
  </Window.Resources>
  <Grid>
    <Grid.RowDefinitions><RowDefinition Height="54"/><RowDefinition Height="*"/><RowDefinition Height="44"/></Grid.RowDefinitions>
    <Border Grid.Row="0" Background="White" BorderBrush="#E0E9E7" BorderThickness="0,0,0,1">
      <DockPanel Margin="20,0"><Border Width="32" Height="32" CornerRadius="7" Background="#105775" VerticalAlignment="Center"><Viewbox Stretch="Uniform"><Canvas Width="64" Height="64"><Path Data="M17.5,15 L17.5,49" Stroke="#FFFFFF" StrokeThickness="7" StrokeStartLineCap="Round" StrokeEndLineCap="Round"/><Path Data="M28.5,32 L36,41 L46.5,17" Stroke="#FFFFFF" StrokeThickness="7" StrokeStartLineCap="Round" StrokeEndLineCap="Round" StrokeLineJoin="Round"/></Canvas></Viewbox></Border><TextBlock Text="简记服务管理" FontWeight="Bold" FontSize="15" Margin="11,0,0,0" VerticalAlignment="Center"/><TextBlock Text="1.0.54" Foreground="#405967" FontSize="12" Margin="8,1,0,0" VerticalAlignment="Center"/></DockPanel>
    </Border>
    <ScrollViewer Grid.Row="1" VerticalScrollBarVisibility="Auto"><StackPanel Margin="26,22">
      <DockPanel Margin="0,0,0,18"><Button x:Name="RefreshButton" Content="刷新状态" DockPanel.Dock="Right" Margin="0"/><StackPanel><TextBlock Text="服务运行状态" FontFamily="SimSun" FontSize="25" FontWeight="Bold"/><TextBlock Text="管理后台服务与自动恢复，不需要打开命令行。" Foreground="#405967" FontSize="13" Margin="0,4,0,0"/></StackPanel></DockPanel>
      <Grid><Grid.ColumnDefinitions><ColumnDefinition/><ColumnDefinition Width="14"/><ColumnDefinition/></Grid.ColumnDefinitions>
        <Border Grid.Column="0" Style="{StaticResource Card}"><StackPanel><DockPanel><TextBlock Text="简记服务" FontSize="16" FontWeight="SemiBold"/><Border HorizontalAlignment="Right" x:Name="ServiceBadge" DockPanel.Dock="Right" Background="#EAF1F1" CornerRadius="12" Padding="9,5"><TextBlock x:Name="ServiceBadgeText" Text="正在检查" Foreground="#405967" FontSize="12" FontWeight="Bold"/></Border></DockPanel><TextBlock x:Name="ServiceMetric" Text="正在检查端口" FontSize="22" FontWeight="Bold" Margin="0,22,0,7"/><TextBlock x:Name="ServiceMeta" Text="正在读取状态…" Foreground="#405967" FontSize="12" LineHeight="20"/><StackPanel Orientation="Horizontal" Margin="0,23,0,0"><Button x:Name="RestartButton" Content="重新启动" Style="{StaticResource PrimaryButton}"/><Button x:Name="StopButton" Content="停止服务" Foreground="#B53231"/></StackPanel></StackPanel></Border>
        <Border Grid.Column="2" Style="{StaticResource Card}"><StackPanel><DockPanel><TextBlock Text="自动恢复" FontSize="16" FontWeight="SemiBold"/><Button HorizontalAlignment="Right" x:Name="WatchdogToggle" Content="停用自动恢复" DockPanel.Dock="Right" Margin="0" Padding="11,5"/></DockPanel><TextBlock x:Name="WatchdogMetric" Text="正在检查" FontSize="22" FontWeight="Bold" Margin="0,22,0,7"/><TextBlock x:Name="WatchdogMeta" Text="正在读取状态…" Foreground="#405967" FontSize="12" LineHeight="20"/><StackPanel Orientation="Horizontal" Margin="0,23,0,0"><Button x:Name="CheckButton" Content="立即检查"/><Button x:Name="LogButton" Content="查看恢复日志"/></StackPanel></StackPanel></Border>
      </Grid>
      <Border Style="{StaticResource Card}" Margin="0,14,0,0" Padding="0"><StackPanel><DockPanel Background="#F1F5F4" Margin="1" LastChildFill="False"><TextBlock Text="最近事件" FontWeight="SemiBold" Margin="16,13"/><Button x:Name="OpenLogFolderButton" Content="打开日志文件夹" Foreground="#105775" Background="Transparent" BorderThickness="0" DockPanel.Dock="Right" Margin="0,4,8,4"/></DockPanel><ListBox x:Name="EventList" BorderThickness="0" MinHeight="112" Padding="12,5" Foreground="#405967"/></StackPanel></Border>
      <TextBlock x:Name="FeedbackText" Text="" Foreground="#105775" FontSize="12" Margin="2,12,0,0" TextWrapping="Wrap"/>
    </StackPanel></ScrollViewer>
    <Border Grid.Row="2" Background="#FBFCF9" BorderBrush="#E0E9E7" BorderThickness="0,1,0,0"><DockPanel Margin="26,0"><TextBlock x:Name="AddressText" Text="服务地址：http://127.0.0.1:8008" Foreground="#405967" FontSize="12" VerticalAlignment="Center"/><TextBlock HorizontalAlignment="Right" Text="管理员权限仅在执行控制操作时请求" DockPanel.Dock="Right" Foreground="#405967" FontSize="12" VerticalAlignment="Center"/></DockPanel></Border>
  </Grid>
</Window>
'@

$reader = [Xml.XmlNodeReader]::new($xaml)
$window = [Windows.Markup.XamlReader]::Load($reader)

# Round40 品牌标：窗口/任务栏图标（安装态取 {app}\jianji-shortcut.ico，Inno 已随包分发；开发态取仓库 assets）
foreach ($iconCandidate in @(
        (Join-Path $script:AppDir 'jianji-shortcut.ico'),
        (Join-Path $script:AppDir 'assets\windows\jianji-shortcut.ico'))) {
    if (Test-Path -LiteralPath $iconCandidate -PathType Leaf) {
        $window.Icon = [Windows.Media.Imaging.BitmapFrame]::Create([Uri]::new((Resolve-Path -LiteralPath $iconCandidate).Path))
        break
    }
}

function Find-Control([string]$Name) { return $window.FindName($Name) }

$serviceBadge = Find-Control 'ServiceBadge'; $serviceBadgeText = Find-Control 'ServiceBadgeText'
$serviceMetric = Find-Control 'ServiceMetric'; $serviceMeta = Find-Control 'ServiceMeta'
$watchdogMetric = Find-Control 'WatchdogMetric'; $watchdogMeta = Find-Control 'WatchdogMeta'
$watchdogToggle = Find-Control 'WatchdogToggle'; $eventList = Find-Control 'EventList'
$feedbackText = Find-Control 'FeedbackText'; $addressText = Find-Control 'AddressText'
$stopButton = Find-Control 'StopButton'; $restartButton = Find-Control 'RestartButton'
$script:WatchdogEnabled = $false

if ($UiSmokeTest) {
    foreach ($controlName in @('RefreshButton', 'RestartButton', 'StopButton', 'WatchdogToggle',
                                'CheckButton', 'LogButton', 'EventList', 'FeedbackText')) {
        if (-not (Find-Control $controlName)) { throw "界面控件缺失：$controlName" }
    }
    Write-Output 'UI_SMOKETEST_OK'
    exit 0
}

function Get-WatchdogEnabled {
    try { return [bool](Get-ScheduledTask -TaskName $script:WatchdogTask -ErrorAction Stop).Settings.Enabled } catch { return $false }
}

function Refresh-ManagerState {
    $port = Get-JianjiPort
    $healthy = Test-JianjiHealth
    $script:WatchdogEnabled = Get-WatchdogEnabled
    $addressText.Text = "服务地址：http://127.0.0.1:$port"
    if ($healthy) {
        $serviceBadge.Background = '#EAF8F0'; $serviceBadgeText.Foreground = '#20735C'; $serviceBadgeText.Text = '● 运行中'
        $serviceMetric.Text = "端口 $port 正常"; $serviceMeta.Text = "健康检查已通过`n开机启动：已启用"; $stopButton.IsEnabled = $true
    } else {
        $serviceBadge.Background = '#EAF1F1'; $serviceBadgeText.Foreground = '#405967'; $serviceBadgeText.Text = '● 已停止'
        $serviceMetric.Text = '服务当前未运行'; $serviceMeta.Text = "端口 $port 未响应`n可点击「启动服务」恢复"; $stopButton.IsEnabled = $false
    }
    $restartButton.Content = if ($healthy) { '重新启动' } else { '启动服务' }
    $watchdogMetric.Text = if ($script:WatchdogEnabled) { '自动恢复已启用' } else { '自动恢复已停用' }
    $watchdogToggle.Content = if ($script:WatchdogEnabled) { '停用自动恢复' } else { '启用自动恢复' }
    $watchdogMeta.Text = if ($script:WatchdogEnabled) { '每 1 分钟检查一次健康状态' } else { '服务异常时不会自动恢复' }
    try {
        if (Test-Path -LiteralPath $script:StatusPath) {
            $status = Get-Content -LiteralPath $script:StatusPath -Raw -Encoding UTF8 | ConvertFrom-Json
            $watchdogMeta.Text += "`n最近检查：$($status.checkedAt) · $($status.message)"
        }
    } catch {}
    $eventList.Items.Clear()
    if (Test-Path -LiteralPath $script:WatchdogLog) {
        @(Get-Content -LiteralPath $script:WatchdogLog -Encoding UTF8 | Select-Object -Last 4) | ForEach-Object { [void]$eventList.Items.Add($_) }
    }
    if ($eventList.Items.Count -eq 0) { [void]$eventList.Items.Add('暂无自动恢复事件；正常健康检查不会反复写日志。') }
}

function Invoke-ElevatedManagerAction([string]$Name, [string]$SuccessMessage) {
    try {
        $arguments = @('-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', "`"$PSCommandPath`"", '-Action', $Name)
        $process = Start-Process -FilePath $script:PowerShellExe -Verb RunAs -ArgumentList $arguments -Wait -PassThru
        if ($process.ExitCode -ne 0) { throw "操作未完成（退出码 $($process.ExitCode)），详情见 data\service-manager.log。" }
        $feedbackText.Foreground = '#20735C'; $feedbackText.Text = $SuccessMessage
    } catch {
        $feedbackText.Foreground = '#B53231'; $feedbackText.Text = $_.Exception.Message
        [System.Windows.MessageBox]::Show($_.Exception.Message, '简记服务管理', 'OK', 'Error') | Out-Null
    }
    Refresh-ManagerState
}

(Find-Control 'RefreshButton').Add_Click({ Refresh-ManagerState; $feedbackText.Text = '状态已刷新。' })
$restartButton.Add_Click({ Invoke-ElevatedManagerAction ($(if (Test-JianjiHealth) { 'RestartService' } else { 'StartService' })) '服务已启动并通过健康检查。' })
$stopButton.Add_Click({
    if ($script:WatchdogEnabled) {
        $choice = [System.Windows.MessageBox]::Show('自动恢复已启用。选择「是」将同时停用自动恢复并停止服务；选择「否」只暂时停止，约 1 分钟后会自动恢复。', '停止简记服务', 'YesNoCancel', 'Warning')
        if ($choice -eq 'Yes') { Invoke-ElevatedManagerAction 'StopBoth' '自动恢复已停用，服务已停止。' }
        elseif ($choice -eq 'No') { Invoke-ElevatedManagerAction 'StopService' '服务已暂时停止，下次检查时将自动恢复。' }
    } else { Invoke-ElevatedManagerAction 'StopService' '服务已停止。' }
})
$watchdogToggle.Add_Click({ if ($script:WatchdogEnabled) { Invoke-ElevatedManagerAction 'DisableWatchdog' '自动恢复已停用。' } else { Invoke-ElevatedManagerAction 'EnableWatchdog' '自动恢复已启用。' } })
(Find-Control 'CheckButton').Add_Click({ Invoke-ElevatedManagerAction 'CheckNow' '已请求立即健康检查。'; Start-Sleep -Milliseconds 500; Refresh-ManagerState })
(Find-Control 'LogButton').Add_Click({ if (Test-Path -LiteralPath $script:WatchdogLog) { Start-Process notepad.exe -ArgumentList "`"$script:WatchdogLog`"" } else { $feedbackText.Text = '尚无自动恢复日志。' } })
(Find-Control 'OpenLogFolderButton').Add_Click({ New-Item -ItemType Directory -Path $script:DataDir -Force | Out-Null; Start-Process explorer.exe -ArgumentList "`"$script:DataDir`"" })

$timer = [Windows.Threading.DispatcherTimer]::new()
$timer.Interval = [TimeSpan]::FromSeconds(10)
$timer.Add_Tick({ Refresh-ManagerState })
$window.Add_Closed({ $timer.Stop() })
Refresh-ManagerState
$timer.Start()
[void]$window.ShowDialog()
