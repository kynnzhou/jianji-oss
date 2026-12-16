"""AI 定时任务的本地时间规则。与周报一致，日历按服务器当地时间，接口时间戳均为毫秒。"""
import calendar
import re
from datetime import datetime, timedelta


_WEEK = '一二三四五六日'
_FIELDS = {'once': {'at'}, 'interval': {'minutes'}, 'daily': {'time'},
           'weekly': {'time', 'weekday'}, 'monthly': {'time', 'day'}}


def validate(schedule: dict) -> dict:
    """创建和预览共用同一份严格校验，不能把缺项或拼错的周期默认为别的计划。"""
    kind = schedule.get('kind')
    if not isinstance(kind, str) or kind not in _FIELDS or set(schedule) != _FIELDS[kind] | {'kind'}:
        raise ValueError('请检查任务周期和时间')
    for key, low, high, message in (
        ('at', 1, 4102444800000, '请填写有效的执行日期（2100 年前）'),
        ('minutes', 1, 525600, '间隔应为 1 到 525600 分钟'),
        ('weekday', 0, 6, '请选择星期几'), ('day', 1, 31, '每月日期应在 1 到 31 之间'),
    ):
        if key in schedule and (type(schedule[key]) is not int or not low <= schedule[key] <= high):
            raise ValueError(message)
    clock = schedule.get('time', '00:00')
    if not isinstance(clock, str) or not re.fullmatch(r'(?:[01][0-9]|2[0-3]):[0-5][0-9]', clock):
        raise ValueError('时间请使用 24 小时制，如 08:30')
    return schedule


def next_run(schedule: dict, now: int, previous: int | None = None) -> int | None:
    """严格晚于 now。错过多次只补一次；间隔沿用原始节拍，短月按月底执行。"""
    kind = validate(schedule)['kind']
    if kind == 'once':
        return schedule['at'] if previous is None and schedule['at'] > now else None
    if kind == 'interval':
        step = schedule['minutes'] * 60000
        base = previous if previous is not None else now
        return base + max(1, (now - base) // step + 1) * step
    local = datetime.fromtimestamp(now / 1000)
    h, m = map(int, schedule['time'].split(':'))
    candidate = local.replace(hour=h, minute=m, second=0, microsecond=0, fold=0)
    if kind == 'monthly':
        def month_day(date):
            return date.replace(day=min(schedule['day'], calendar.monthrange(date.year, date.month)[1]))
        candidate = month_day(candidate)
        if candidate <= local:
            candidate = month_day(candidate.replace(day=1) + timedelta(days=32))
    else:
        if kind == 'weekly':
            candidate += timedelta(days=(schedule['weekday'] - local.weekday()) % 7)
        if candidate <= local:
            candidate += timedelta(days=7 if kind == 'weekly' else 1)
    return int(candidate.timestamp() * 1000)


def describe(schedule: dict) -> str:
    kind = schedule['kind']
    if kind == 'once':
        return datetime.fromtimestamp(schedule['at'] / 1000).strftime('%Y-%m-%d %H:%M 执行一次')
    if kind == 'interval':
        return f"每隔 {schedule['minutes']} 分钟"
    prefix = '每天'
    if kind == 'weekly':
        prefix = '每周' + _WEEK[schedule['weekday']]
    elif kind == 'monthly':
        prefix = f"每月 {schedule['day']} 日" + ('（短月取月底）' if schedule['day'] > 28 else '')
    return f"{prefix} {schedule['time']}"


_NUMBER = r'[0-9]{1,6}|[零〇一二两三四五六七八九十]{1,3}'
_PERIOD = re.compile(
    rf'每\s*(?:周|星期|礼拜)\s*(?P<week>[一二三四五六日天1-7])|每\s*月\s*(?P<day>{_NUMBER})\s*[日号]|每\s*[日天]'
    rf'|(?P<repeat>每(?:\s*隔)?|隔)(?:\s*(?P<count>{_NUMBER}))?(?:\s*个)?\s*(?P<unit>分钟|小时|天)'
    rf'|(?P<delay>{_NUMBER})(?:\s*个)?\s*(?P<delayunit>分钟|小时|天)\s*后'
    r'|(?P<date>今天|明天|后天|[0-9]{4}\s*[-年/]\s*[0-9]{1,2}\s*[-月/]\s*[0-9]{1,2}(?![0-9])(?:\s*[号日])?)')
_CLOCK = re.compile(rf'\s*(?:(?P<ampm>早上|上午|下午|中午|晚上|凌晨|早晨|夜里|晚|早)\s*)?'
                    rf'(?P<hour>{_NUMBER})\s*(?:[:：]\s*(?P<mm>[0-9]{{1,2}})(?![0-9])'
                    rf'|[点时](?:\s*(?P<half>半)|\s*(?P<min>{_NUMBER})(?:\s*分)?)?)')


def _number(text):
    if text.isdecimal():
        return int(text)
    digits = text.replace('两', '二').replace('〇', '零')
    if not re.fullmatch(r'[一二三四五六七八九]?十[一二三四五六七八九]?|零?[零一二三四五六七八九]', digits):
        raise ValueError('请使用阿拉伯数字填写时间')
    a, sep, b = digits.partition('十')
    nums = '零一二三四五六七八九'
    if sep:
        return (nums.index(a) if a else 1) * 10 + nums.index(b)
    return nums.index(a[-1])


def _clock(match):
    h = _number(match['hour'])
    m = 30 if match['half'] else _number(match['mm'] or match['min'] or '0')
    marker = match['ampm']
    if marker and h > 12:
        raise ValueError('请检查上午或下午的时间')
    if marker in ('下午', '晚上', '夜里', '晚') and h < 12 or marker == '中午' and h < 6:
        h += 12
    if marker == '凌晨' and h == 12:
        h = 0
    if not 0 <= h <= 23 or not 0 <= m <= 59:
        raise ValueError('请检查小时和分钟')
    return h, m


def preview(text: str, now: int) -> dict:
    """只解析明确的中文时间表达，保留原始任务指令供确认。绝不调用模型或写库。"""
    text = re.sub(r'^(?:请|帮我|请帮我|设置|安排|在|于|定时|创建任务|[：:，,\s])+', '', text.strip())
    # 在原文上匹配，日期与小时之间的空白是数字边界，正文也沿用原始偏移。
    period = _PERIOD.match(text)
    if not period:
        raise ValueError('请在开头写明时间，例如“每周五下午 6 点总结本周笔记”')
    end = period.end()
    if period['repeat'] or period['delay']:
        n = _number(period['count'] or period['delay'] or '1')
        minutes = n * {'分钟': 1, '小时': 60, '天': 1440}[period['unit'] or period['delayunit']]
        schedule = {'kind': 'interval', 'minutes': minutes} if period['repeat'] else {
            'kind': 'once', 'at': now + minutes * 60000}
    else:
        match = _CLOCK.match(text, end)
        if not match:
            raise ValueError('请写明几点执行，例如“每天 08:30 整理昨日笔记”')
        end = match.end()
        h, m = _clock(match)
        clock = f'{h:02d}:{m:02d}'
        if period['week']:
            day = period['week'].replace('天', '日')
            schedule = {'kind': 'weekly', 'time': clock, 'weekday': int(day) - 1 if day.isdecimal() else _WEEK.index(day)}
        elif period['day']:
            schedule = {'kind': 'monthly', 'time': clock, 'day': _number(period['day'])}
        elif period['date']:
            date = period['date']
            if date in ('今天', '明天', '后天'):
                local = datetime.fromtimestamp(now / 1000) + timedelta(days=('今天', '明天', '后天').index(date))
            else:
                try:
                    local = datetime(*map(int, re.findall('[0-9]+', date)))
                    if not 1971 <= local.year <= 2100:
                        raise ValueError
                except ValueError:
                    raise ValueError('请检查执行日期') from None
            at = local.replace(hour=h, minute=m, second=0, microsecond=0)
            schedule = {'kind': 'once', 'at': int(at.timestamp() * 1000)}
        else:
            schedule = {'kind': 'daily', 'time': clock}
    if next_run(schedule, now) is None:
        raise ValueError('单次任务的执行时间必须晚于现在')
    prompt = re.sub(r'^(?:[，,:：、。\s]|帮我|请|自动|执行一次|一次)+', '', text[end:]).strip()
    if not prompt or len(prompt) > 2000:
        raise ValueError('请填写要生成的笔记内容，最多 2000 字')
    return {'title': prompt.splitlines()[0][:60], 'prompt': prompt, 'schedule': schedule, 'enabled': False}
