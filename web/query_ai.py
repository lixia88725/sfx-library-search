import json
import re
import urllib.error
import urllib.request
from threading import BoundedSemaphore

from config import cfg

DEFAULT = "你是影视音效检索助手。把用户描述转换为麦克风能录到的声音。给出三个简短、可检索的表达。保留声源、动作、远近和强弱变化，不臆造材质、场景或距离。声音明确时从不同角度描述同一个声音，信息少时允许相近。中英文意思一致；不要杜撰文件名或声称听过。"
slots = BoundedSemaphore(1)
# Preserve the primary English field for older pages. Extra phrases are
# optional and belong only to the same selected Chinese description.
FORMAT = """
网页固定要求（优先于以上有关数量或格式的指令）：只输出 JSON 对象，items 数组恰好三项。
每项格式为 {"zh":"简短中文声音描述","en":"English sentence","short":"short English phrase","alt":"alternate English sentence"}。四个字段均为字符串。
每项的三条英文描述同一个中文声音。en 用简短自然的句子，声源和动作优先；short 用精简短语；alt 换用常见听觉动词。只写英文。保持声源、动作、次数、材质、远近、速度和强弱变化一致，未知声源保持未知。不得为了区分表述添加原文没有的细节、背景、场景或声音。信息少时允许相近。
"""


def english(value):
    return (
        isinstance(value, str)
        and 0 < len(value.strip()) <= 500
        and re.search("[a-zA-Z]", value) is not None
        and not re.search(r"[\u3400-\u9fff]", value)
    )


def candidate(item):
    if (
        not isinstance(item, dict)
        or not isinstance(item.get("zh"), str)
        or not 0 < len(item["zh"].strip()) <= 500
        or not english(item.get("en"))
    ):
        raise ValueError("未能生成三个完整方向，请重试或按原文搜索。")
    main = item["en"].strip()
    variants = []
    for field in ("short", "alt"):
        value = item.get(field)
        # Some replies wrap a phrase in an array. Take at most one per field.
        if isinstance(value, list):
            value = next((v for v in value if english(v)), None)
        if english(value):
            variants.append(value.strip())
    return {
        "zh": item["zh"].strip(),
        "en": main,
        "variants": unique_variants(main, variants),
    }


def unique_variants(main, variants):
    def key(text):
        return " ".join(re.findall(r"[a-z0-9]+", text.casefold()))

    seen = {key(main)}
    extra = []
    for text in variants:
        label = key(text)
        if label and label not in seen:
            seen.add(label)
            extra.append(text.strip())
    return extra


def improve_with_prompt(d, prompt, read_key):
    q = d.get("query")
    if not isinstance(q, str) or not 0 < len(q.strip()) <= 500:
        raise ValueError("请输入不超过 500 字的描述。")
    if not isinstance(prompt, str) or not 0 < len(prompt.strip()) <= 4000:
        raise ValueError("请输入 1 至 4000 字的提示词。")
    key = read_key()
    if not slots.acquire(False):
        raise ValueError("正在优化另一条描述，请稍候。")
    try:
        body = dict(
            model=cfg["deepseek_model"],
            thinking={"type": "disabled"},
            max_tokens=1000,
            response_format={"type": "json_object"},
            messages=[
                dict(role="system", content=prompt.strip() + FORMAT),
                dict(role="user", content=q),
            ],
        )
        if (
            not key.isascii()
            or not key.isprintable()
            or any(ch.isspace() for ch in key)
        ):
            raise ValueError("请检查服务端的 DeepSeek 密钥格式。")
        req = urllib.request.Request(
            "https://api.deepseek.com/chat/completions",
            json.dumps(body).encode(),
            {"Content-Type": "application/json", "Authorization": "Bearer " + key},
        )
        try:
            with urllib.request.urlopen(req, timeout=25) as r:
                items = json.loads(json.load(r)["choices"][0]["message"]["content"])[
                    "items"
                ]
            if not isinstance(items, list) or len(items) != 3:
                raise ValueError("未能生成三个完整方向，请重试或按原文搜索。")
            return {"items": [candidate(item) for item in items]}
        except (KeyError, IndexError, TypeError, json.JSONDecodeError):
            raise ValueError("未能生成三个完整方向，请重试或按原文搜索。") from None
        except urllib.error.HTTPError as e:
            raise ValueError(
                {
                    401: "AI 改写服务认证失败，仍可直接搜索。",
                    402: "DeepSeek 账户余额不足。",
                    429: "DeepSeek 请求受限，请稍后再试。",
                }.get(e.code, "DeepSeek 暂时无法处理请求。")
            ) from None
        except (OSError, ValueError):
            raise ValueError("AI 改写未完成，请重试或按原文搜索。") from None
    finally:
        slots.release()
