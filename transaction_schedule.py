"""Box 19 is produced Tuesday through Saturday, using the KST calendar."""


def production_day(day):
    return day.weekday() not in (6, 0)


def off_day_notice(day):
    return (f'{day.month}/{day.day}({"월화수목금토일"[day.weekday()]}) 신규 등록 실거래가\n\n'
            '일요일·월요일은 제작하지 않습니다.\n화요일~토요일에 업데이트됩니다.')
