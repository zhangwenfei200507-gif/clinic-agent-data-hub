"""按口腔术语定位独立文献标题与指南小节。关联词参与召回，不加入诊断或本体匹配。"""
import re

# 左列为检索触发词，右列为检索相关概念，单向扩展，避免二次传递。
_RELATED = (
    ("种植牙 种牙 种一颗牙 种植一期 植入", "种植 术前评估 植入术 种植时机 植体材料"),
    ("种植体周围 种植周围", "种植体周围炎 种植体周围疾病 种植体周围病"),
    ("上颌窦提升", "上颌窦底提升 上颌窦内提升 上颌窦外提升 上颌窦炎"),
    ("复诊 复查 维护 质保 保质", "维护护理 长期维护"),
    ("牙套 佩戴 戴多", "每日佩戴 佩戴时长"),
    ("隐形", "隐形正畸"),
    ("深覆颌 深覆合 深覆盖", "深覆合 深覆盖 上前牙突出"),
    ("咬合 夜磨牙", "咬合调整 磨牙症 夜磨牙 咬合保护"),
    ("超声骨刀 微创拔", "微创拔除 智齿拔除手术"),
    ("冠周炎 发炎", "抗菌药物 智齿"),
    ("急性感染", "当日急诊 根尖周炎"),
    ("喷砂", "粉末气流"),
    ("萎缩 退缩 牙根暴露", "软组织美学 软组织增量 根面覆盖 洁牙"),
    ("疼痛 疼不疼 无痛", "局麻药 局部麻醉"),
    ("局麻 麻醉", "局麻不良反应 局麻药"),
    ("抗凝 华法林", "维生素k拮抗剂"),
    ("嵌体", "全瓷嵌体 治疗后牙体保护"),
    ("保持器", "正畸保持 牙齿位置稳定 正畸长期保持"),
    ("镶牙", "牙槽骨缺损 义齿修复"),
    ("全瓷 烤瓷", "氧化锆瓷冠 金属瓷冠 单体cad/cam"),
    ("复查 间隔", "支持性牙周治疗"),
    ("gbr 骨增量 骨再生", "骨增量 引导骨再生 骨粉 骨膜"),
    ("无牙颌 all-on", "全口种植 全口义齿 覆盖义齿"),
    ("术后 护理", "术后护理"),
    ("种植牙 种牙 种一颗牙 种植一期", "术前系统评估 术前高危全身因素"),
    ("吸烟 糖尿病 地舒单抗", "术前高危全身因素"),
    ("取模 戴冠", "植体材料"),
    ("牙冠 戴冠", "治疗后牙体保护"),
    ("几次 多次", "单次与多次"),
    ("正畸 矫正", "正畸初诊 隐形矫治"),
    ("慢性牙周炎", "牙周支持维护治疗"),
    ("抗菌药物 抗生素", "抗菌药物合理使用"),
    ("复查 维护", "随访 维护护理"),
    ("矫正 正畸 矫治", "正畸 矫治 错颌"),
    ("隐形牙套 隐形矫正", "隐形矫治 无托槽"),
    ("地包天 反颌 反合", "反颌 反合 iii类 ⅲ类"),
    ("儿童 替牙期", "儿童 青少年"),
    ("支抗钉 微种植钉", "支抗钉 微种植体"),
    ("补牙 深龋 蛀牙 蛀了 龋齿 龋病 窟窿 虫牙 烂洞 有洞", "龋齿 龋病 龋齿修复 树脂充填 修复治疗"),
    ("牙冠 戴冠 全瓷 烤瓷", "全瓷冠 烤瓷冠"),
    ("抽神经 抽牙神经 杀神经 根管", "根管治疗"),
    ("再治疗", "根管再治疗 非手术再治疗 根管治疗难度 器械断裂"),
    ("智齿 尽头牙", "智齿 第三磨牙"),
    ("牙龈出血 牙龈红肿 龈炎", "牙龈疾病 牙周健康 牙周基础治疗 牙周炎分类 牙龈疾病新共识 i-iii期牙周炎"),
    ("洗牙 洗完牙 洁牙", "洁牙 洁治"),
    ("菌斑 牙结石 牙缝", "洁牙 洁治 牙周基础治疗 牙间清洁"),
    ("喷砂", "喷砂抛光 气流抛光 气粉水射流"),
    ("牙龈萎缩 牙根暴露", "牙龈退缩 根面覆盖"),
    ("刮治", "龈下刮治 根面平整"),
    ("牙齿松动 松牙", "Ⅳ期牙周炎 iv期牙周炎 牙齿维持"),
    ("牙周炎", "牙周基础治疗 牙周炎治疗 s3级牙周炎"),
    ("阿仑膦酸", "双膦酸盐"),
    ("交叉过敏", "青霉素过敏 头孢菌素类"),
    ("牙冠", "全瓷冠 高嵌体"),
    ("孕妇 怀孕 妊娠", "妊娠期 孕妇"),
    ("骨质疏松 双膦酸盐 地舒单抗 mronj 阿仑膦酸", "抗骨吸收 颌骨坏死 药物相关颌骨坏死"),
    ("利伐沙班 达比加群 阿哌沙班", "口服抗凝药 直接口服抗凝药"),
    ("华法林 抗凝 阿司匹林", "抗凝 抗血小板 口服抗栓药"),
    ("头孢", "头孢菌素"),
    ("局麻 麻药 阿替卡因 利多卡因", "局麻药 局部麻醉"),
    ("感染 冠周炎 阿莫西林", "抗菌药物"),
)


class EvidenceFocus:
    def __init__(self, topic, terms):
        self.topic = topic.lower()
        self.related = list(dict.fromkeys(
            word for keys, words in _RELATED if any(k in self.topic for k in keys.split())
            for word in words.split()
        ))
        if re.search("种植|植体", self.topic) and re.search("复查|维[护持]|质保|保质", self.topic):
            self.related = ["种植体周围病", "种植体周围疾病", "维护护理", "软组织美学"]
        if re.search("咬合|夜磨牙", self.topic):
            self.related = ["咬合调整", "植体材料", "高嵌体", "长期保持", "磨牙症"]
        if re.search("正畸|矫正|矫治", self.topic) and re.search("疗程|时间|多久", self.topic):
            self.related.extend(["加速正畸", "逾期复诊"])
        if re.search("松动|松牙", self.topic):
            self.related.extend(["支持性牙周治疗", "牙周基础治疗"])
        if re.search("神经|根管", self.topic) and "疼" in self.topic:
            self.related.extend(["封药期间", "局麻药"])
        if "洗牙" in self.topic and re.search("多久|定期|间隔", self.topic):
            self.related.extend(["牙周支持维护", "支持性牙周治疗"])
        if "正畸" in self.topic and "拔牙" in self.topic:
            self.related.extend(["牙列拥挤", "间隙获取"])
        if "保持器" in self.topic:
            self.related = ["保持器", "正畸保持", "牙齿位置稳定", "正畸长期保持"]
        if "牙冠" in self.topic:
            self.related.extend(["全瓷冠、高嵌体", "牙体保护"])
        if "嵌体" in self.topic:
            self.related = [t for t in self.related if t not in {"树脂充填", "龋齿修复", "修复治疗"}]
        self.direct = {t.lower() for t in terms if len(t) >= 2 and t.lower() in self.topic}
        # 连续短语比拆散的通用二字词更能定位具体病种与术式。
        self.phrases = {p[i:i+4] for p in re.findall(r"[一-鿿]+", self.topic)
                        for i in range(len(p) - 3)}

    def bonus(self, dtype, title, heading):
        if dtype not in ("SOP", "GUIDELINE", "PRICE_POLICY", "PUBMED_GUIDELINE",
                         "FDA_DRUG_LABEL", "CONTRAINDICATION"):
            return 0.0
        paper = dtype == "PUBMED_GUIDELINE"
        field = (title if paper else heading or "").lower()
        exact = [word for word in self.direct if word in field]
        phrase = sum(t in field for t in self.phrases)
        related = [word for word in self.related if word in field]
        specific = any(len(word) >= 4 for word in related)
        if dtype in ("FDA_DRUG_LABEL", "CONTRAINDICATION"):
            # 直接命中的药品标题或禁忌优先于仅涉及同类药物的文献。
            if dtype == "CONTRAINDICATION":
                risk = ("吸烟", "糖尿病", "高血压", "过敏", "双膦酸盐", "地舒单抗", "抗凝", "妊娠", "华法林")
                if any(t in self.topic and t in field for t in risk):
                    return 0.42
                if "双膦酸盐" in self.related and "双膦酸盐" in field:
                    return 0.52
                if "儿童" in self.topic and "儿童" in field and "局麻" in self.topic and re.search("麻|卡因", field):
                    return 0.35
                return 0.0
            if any(t in title and t in self.topic for t in ("华法林", "利伐沙班", "利多卡因")):
                return 0.48
            if "头孢" in field and "头孢" in self.topic:
                return 0.15
            if any(p in title.lower() for p in self.phrases):
                return 0.42
            return 0.0
        if dtype == "PRICE_POLICY":
            if re.search(r"分类|规范|风险|禁忌|过敏|感染|穿孔|出血|术后|能否|几次|多久", self.topic):
                return 0.0
            if "根管治疗" in field or re.search("每天|牙套|维护|小时", self.topic):
                return 0.0
            return 0.76 if phrase or specific or len(exact) >= 2 or "骨粉" in related else 0.0
        if paper:
            if "牙列拥挤" in related or "正畸保持" in related:
                return 0.42
            if ("儿童" in field or "青少年" in field) and not re.search("儿童|乳牙|青少年|替牙|窝沟|深覆", self.topic):
                return -0.20
            if "颌骨坏死" in related and "共识" in field:
                return 0.54 if "中国" in field or "亚太" in field else 0.28
            if "种植体周围炎" in related:
                return 0.38 + min(phrase, 3) * 0.04
            if "牙齿维持" in self.related and "iv期" not in field and "ⅳ期" not in field and "维持" not in field:
                return 0.0
            if specific and ("s3级" in field or any(len(t) >= 5 for t in related)):
                if "周围疾病" in field and not phrase and "维护护理" not in related:
                    return 0.14
                return 0.36
            if not (specific or phrase or any(len(t) >= 3 for t in exact)):
                return 0.0
            return 0.12 + 0.06 * min(phrase, 2) + 0.04 * specific
        return (0.06 * min(len(exact), 2) + 0.09 * min(phrase, 2)
                + 0.05 * min(len(related), 2) + 0.20 * specific
                + 0.15 * any(len(t) >= 5 for t in related)
                + 0.15 * bool("核心流程" in field and (exact or related)))
