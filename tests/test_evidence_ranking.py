from dental_hub.knowledge.evidence_ranking import EvidenceFocus


def test_heading_specificity_not_shared_title():
    focus = EvidenceFocus('上颌窦提升', ['上颌窦', '提升'])
    assert focus.bonus('GUIDELINE', '种植与上颌窦提升', '上颌窦内提升术') > focus.bonus(
        'GUIDELINE', '种植与上颌窦提升', '数字导板')


def test_primary_topic_beats_incidental_mention():
    focus = EvidenceFocus('种植体周围炎', ['种植体', '周围炎'])
    assert focus.bonus('PUBMED_GUIDELINE', '种植体周围炎治疗研究', '临床共识') > focus.bonus(
        'PUBMED_GUIDELINE', '种植体材料', '临床共识')
    assert focus.bonus('PRICE_POLICY', '种植体价目', '种植体材料') == 0


def test_no_unanchored_expansion():
    assert not EvidenceFocus('外星型号', []).related
    assert '龋齿' in EvidenceFocus('蛀牙', []).related
    assert '龋齿修复' in EvidenceFocus('后槽牙黑了个窟窿怎么修补', []).related
    assert '种植时机' in EvidenceFocus('做一颗种植牙从植入到戴冠步骤', []).related
