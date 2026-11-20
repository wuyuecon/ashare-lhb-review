"""Synthetic offline test data, not market observations or investment examples."""
import copy


def fixture():
    raw = dict(daily=[], buy=[], sell=[])

    def disclosure(code, trade_id, reason, total=1000, amounts=None):
        raw['daily'].append(dict(
            SECURITY_CODE=code, SECURITY_NAME_ABBR='模拟样本' + code[-1],
            SECURITY_TYPE_CODE='058001001', TRADE_ID=trade_id,
            TRADE_DATE='2026-11-19 00:00:00', EXPLANATION=reason,
            TRADE_MARKET='沪深主板', MARKET='示例', CLOSE_PRICE=10,
            CHANGE_RATE=-2, TURNOVERRATE=25, ACCUM_AMOUNT=100000,
            BILLBOARD_BUY_AMT=total, BILLBOARD_SELL_AMT=400,
            BILLBOARD_NET_AMT=total-400))
        for side, values in [('buy', amounts or [600, 200, 100, 60, 40]),
                             ('sell', [200, 100, 50, 30, 20])]:
            for i, amount in enumerate(values):
                row = dict(SECURITY_CODE=code, TRADE_ID=trade_id,
                           OPERATEDEPT_NAME='机构专用' if amounts and i in (1, 2) else '模拟营业部' + str(i),
                           OPERATEDEPT_CODE=side + str(i), BUY=None, SELL=None, NET=None)
                row[side.upper()] = amount
                raw[side].append(row)

    disclosure('600101', '1', '日涨幅偏离值达到7%')
    disclosure('600101', '2', '日换手率达到20%')
    disclosure('002101', '3', '日换手率达到20%', 10000, [2500, 2000, 1500, 600, 400])
    disclosure('600101', '4', '连续三个交易日累计偏离值达20%')
    for code, kind in [('200488', 'B_SHARE'), ('123255', 'BOND')]:
        raw['daily'].append(dict(SECURITY_CODE=code, SECURITY_TYPE_CODE=kind))
    return copy.deepcopy(raw)
