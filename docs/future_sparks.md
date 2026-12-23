# Spark selection and extra rerolls: prep notes

Two JP features Global doesn't have yet. Read 2026-12-23. No Global date found.

## Rules in JP

**Spark selection** (因子指定, 4th anniversary, February 2025)

- Before completing the career, designate one spark: a blue (stat) or a pink (aptitude). It is then
  sure to be the one rolled. ([Dengeki](https://dengekionline.com/article/202502/34559))
- A pink needs aptitude A or better at the end of the career.
  ([20 Mammoth](https://note.com/200000is/n/nb6fd011eef93))
- 100 jewels each time, or free for 30 days with the pass (因子指定パス).
  ([Kamigame](https://kamigame.jp/umamusume/page/331148042881269302.html))
- Both guides describe one spark, blue **or** pink. If one of each turns out to be allowed, set
  `picks: 2`.

**Extra rerolls** (因子再獲得, extended at the 3.5th anniversary, August 2024)

- 3 rerolls per career, so 4 rolls to choose from. The first costs 30 TP, the next two 30 jewels
  each. All are free with the pass (因子再獲得パス). ([Kamigame](https://kamigame.jp/umamusume/page/331148042881269302.html),
  [Uma Musume Lab](https://umamusumelabo.com/beginner/insi-saikakutoku))
- Campaigns have added one more a day, 5 rolls in total.
- A reroll replaces the whole set of sparks. Nothing found describes rerolling a single spark.

## Odds used

From 22,411 careers ([blue](https://umamusustation.com/blue_factor_analysis.html),
[pink](https://umamusustation.com/factor/red_factor_analysis.html), 2021):

| Spark | 1★ | 2★ | 3★ |
|---|---|---|---|
| Blue, stat below 600 | 90.2% | 9.8% | 0% |
| Blue, 600 to 1099 | 49.0% | 45.2% | 5.8% |
| Blue, 1100 or more | 20.2% | 69.2% | 10.6% |
| Pink, any aptitude at A or S | 19.5% | 70.4% | 10.1% |

The blue stat is picked evenly among the five, the pink evenly among aptitudes at A or S. The 36
rolls recorded on Global fit: no pink below A, no 3★ blue below 600.

## What is built

- `gm/spark_rolls.py`: roll odds, `recommend` (which spark to designate for a preset and a number of
  rolls) and `reroll` (chance that the rerolls left beat the best colors so far).
- Spark selection screen: rerolls left, from the packet's `lottery_remain_num`. Works today, and with
  any number of rerolls.
- Final screen: the spark to designate. Off until `spark_selection: enabled: true` in `config.yaml`;
  set `rolls` to the number you will use.

## To check when Global gets them (VERIFY)

- Whether the designated spark holds on every reroll. The advice assumes it does.
- Whether designating changes the star odds. Assumed not.
- Whether the packets report the designated spark, perhaps in `factor_relottery_info_array`. Until
  then the reroll chance assumes none was designated.
- That a third or fourth roll still arrives in `single_mode_factor_lottery_common` with every earlier
  set. The one reroll on Global does.
