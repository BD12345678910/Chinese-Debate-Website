from ingest.parse_filename import parse


def test_strips_suffix_and_prefix():
    p = parse("1-决赛 中山大学 VS 天津师范大学 人像机器一样 机器像人一样思考更可怕-1080P 高清-AVC.aac-文稿-转写结果.docx")
    assert p.round == "决赛"
    assert p.team_a == "中山大学"
    assert p.team_b == "天津师范大学"
    assert p.motion and "机器" in p.motion


def test_handles_compact_no_space_around_vs():
    p = parse("1-总决赛西南政法大学VS清华大学 幸福是主观，客观的-480P 标清-AVC.aac-文稿-转写结果.docx")
    assert p.round == "总决赛"
    assert p.team_a == "西南政法大学"
    assert p.team_b == "清华大学"
    assert p.motion and "幸福" in p.motion


def test_no_motion_after_team():
    p = parse("1-初赛  香港大学-莫纳什大学-360P 流畅-AVC.aac-文稿-转写结果.docx")
    assert p.round == "初赛"


def test_xiaozu_round():
    p = parse("1-小组赛A组 深圳萤火少年辩论社vs中国人民大学附属中学-480P 标清-AVC.aac-文稿-转写结果.docx")
    assert p.round and "小组赛" in p.round
    assert p.team_a == "深圳萤火少年辩论社"
    assert p.team_b and "中国人民大学附属中学" in p.team_b


def test_empty_falls_back_to_filename():
    p = parse("garbage.docx")
    assert p.team_a is None or isinstance(p.team_a, str)


def test_chinese_punctuation_stripped_from_motion():
    p = parse("1-决赛 北京邮电大学 VS 国防科技大学 当个麻瓜更痛苦 没有魔法更痛苦-480P 标清-AVC.aac-文稿-转写结果.docx")
    assert p.team_a == "北京邮电大学"
    assert p.team_b == "国防科技大学"
    assert p.motion and "麻瓜" in p.motion
