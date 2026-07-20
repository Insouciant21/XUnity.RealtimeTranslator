from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from translator_config import (
    DEFAULT_DOMAIN_PROMPT,
    InstallContext,
    IniDocument,
    bulk_update_terms,
    find_unescaped_equals,
    get_state,
    merge_terms,
    migrate_legacy_config,
    read_terms,
    save_settings,
    write_terms,
)
from configurator import ConfiguratorHandler, _resolve_extraction_source
from term_consistency import find_term_consistency_issues, is_semantic_embedding
from terminology_ai import (
    TERM_CATEGORIES,
    _chat_json,
    build_openai_compatible_translation_body,
    collect_source_candidates_from_text,
    parse_source_text,
    extract_terms_with_ai,
    translate_terms_with_ai,
    test_openai_compatible_translation,
)
from translation_alignment import (
    AlignmentCandidate,
    GlossaryTerm,
    align_candidates_with_ai,
    apply_alignment_changes,
    backup_translation_cache,
    collect_alignment_candidates,
)


class IniDocumentTests(unittest.TestCase):
    def test_updates_existing_key_and_preserves_other_sections(self) -> None:
        ini = IniDocument(["[Service]", "Endpoint=Old", "", "[General]", "Language=ja"])
        ini.set("Service", "Endpoint", "RealtimeTranslate")
        ini.set("RealtimeTranslator", "MaxConcurrency", 4)

        self.assertEqual(ini.get("Service", "Endpoint"), "RealtimeTranslate")
        self.assertEqual(ini.get("General", "Language"), "ja")
        self.assertEqual(ini.get_int("RealtimeTranslator", "MaxConcurrency", 0), 4)

    def test_finds_first_unescaped_equals(self) -> None:
        value = r"<color\=#fff>アリサ</color>=<color\=#fff>艾丽莎</color>"
        index = find_unescaped_equals(value)
        self.assertEqual(value[index - 1 : index + 2], ">=<")

    def test_removes_obsolete_setting(self) -> None:
        ini = IniDocument(["[QwenMT]", "Model=qwen-mt-flash", "TerminologyModel=qwen3.6-flash"])
        ini.remove("QwenMT", "TerminologyModel")
        self.assertEqual(ini.get("QwenMT", "TerminologyModel", "missing"), "missing")
        self.assertEqual(ini.get("QwenMT", "Model"), "qwen-mt-flash")

    def test_removes_legacy_section(self) -> None:
        ini = IniDocument(["[DeepSeekV4]", "Model=legacy-model", "", "[General]", "Language=ja"])
        ini.remove_section("DeepSeekV4")
        self.assertEqual(ini.get("DeepSeekV4", "Model", "missing"), "missing")
        self.assertEqual(ini.get("General", "Language"), "ja")


class TerminologyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        (self.root / "AutoTranslator").mkdir()
        self.context = InstallContext(self.root)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_default_domain_prompt_is_game_neutral(self) -> None:
        prompt = get_state(self.context)["realtime"]["domainPrompt"]

        self.assertEqual(prompt, DEFAULT_DOMAIN_PROMPT)
        self.assertIn("configured target language", prompt)
        self.assertIn("speaker intent", prompt)
        self.assertIn("glossary targets as canonical", prompt)
        self.assertIn("Unity rich-text tags", prompt)
        self.assertLess(len(prompt), 2500)

    def test_runtime_profile_supplies_game_specific_defaults(self) -> None:
        profile_path = self.context.auto_translator / "ConfiguratorProfile.json"
        profile_path.write_text(
            json.dumps(
                {
                    "displayName": "Example Game",
                    "executableName": "ExampleGame.exe",
                    "domainPrompt": "Use concise adventure dialogue.",
                    "terminologyTranslationInstructions": "Keep royal titles formal.",
                    "terminologyLanguagePolicy": "ja",
                }
            ),
            encoding="utf-8",
        )

        context = InstallContext.load(self.root)
        state = get_state(context)

        self.assertEqual(context.profile.display_name, "Example Game")
        self.assertEqual(context.profile.executable_name, "ExampleGame.exe")
        self.assertEqual(state["realtime"]["domainPrompt"], "Use concise adventure dialogue.")
        self.assertTrue(state["profile"]["configured"])
        self.assertEqual(state["profile"]["terminologyLanguagePolicy"], "ja")

    def test_write_and_merge_terms(self) -> None:
        write_terms(
            self.context,
            [{"source": "アリサ", "target": "艾丽莎", "category": "character", "enabled": True}],
        )
        changed = merge_terms(
            self.context,
            [
                {
                    "source": "星見亭",
                    "target": "观星亭",
                    "category": "place",
                    "enabled": True,
                    "confidence": 0.96,
                    "origin": "ai:test",
                }
            ],
        )

        self.assertEqual(changed, 1)
        self.assertEqual({item["source"] for item in read_terms(self.context)}, {"アリサ", "星見亭"})
        raw = json.loads(self.context.terminology_path.read_text(encoding="utf-8"))
        self.assertEqual(raw["version"], 1)

    def test_bulk_update_terms_deletes_and_toggles_selected_entries(self) -> None:
        write_terms(
            self.context,
            [
                {"source": "アリサ", "target": "艾丽莎", "enabled": True},
                {"source": "星見亭", "target": "观星亭", "enabled": True},
                {"source": "ヴァルハルト", "target": "瓦尔哈特", "enabled": False},
            ],
        )

        self.assertEqual(bulk_update_terms(self.context, ["アリサ"], "disable"), 1)
        self.assertEqual(bulk_update_terms(self.context, ["星見亭"], "delete"), 1)
        terms = {item["source"]: item for item in read_terms(self.context)}
        self.assertEqual(set(terms), {"アリサ", "ヴァルハルト"})
        self.assertFalse(terms["アリサ"]["enabled"])
        self.assertEqual(bulk_update_terms(self.context, ["missing"], "delete"), 0)

    def test_candidate_collection_includes_contextual_proper_noun(self) -> None:
        translation = self.root / "translations.txt"
        translation.write_text(
            "アリサ=艾丽莎\n"
            "アリサは星見亭へ向かった=艾丽莎前往了观星亭\n"
            "【アリサ】が仲間になった=【艾丽莎】成为了同伴\n"
            "決定=确定\n",
            encoding="utf-8",
        )
        candidates = collect_source_candidates_from_text(
            translation.read_text(encoding="utf-8"),
            limit=20,
            minimum_support=1,
            source_language="ja",
        )
        selected = next(item for item in candidates if item.source == "アリサ")

        self.assertEqual(selected.target, "")
        self.assertGreaterEqual(selected.support, 2)
        self.assertGreaterEqual(selected.bracketed, 1)
        self.assertTrue(selected.contexts)

    def test_candidate_collection_adds_bracketed_term_without_standalone_line(self) -> None:
        translation = self.root / "translations.txt"
        translation.write_text("【騎士レオン】が城門を離れた=【骑士雷昂】离开了城门\n", encoding="utf-8")

        candidates = collect_source_candidates_from_text(
            translation.read_text(encoding="utf-8"),
            limit=20,
            minimum_support=1,
            source_language="ja",
        )

        self.assertTrue(any(item.source == "騎士レオン" and item.target == "" for item in candidates))

    def test_extraction_can_exclude_existing_terms(self) -> None:
        translation = self.root / "translations.txt"
        translation.write_text("アリサ=艾丽莎\n【星見亭】へ向かった=前往【观星亭】\n", encoding="utf-8")

        candidates = collect_source_candidates_from_text(
            translation.read_text(encoding="utf-8"),
            limit=20,
            minimum_support=1,
            excluded_sources={"アリサ"},
        )

        self.assertNotIn("アリサ", {item.source for item in candidates})
        self.assertIn("星見亭", {item.source for item in candidates})

    def test_source_candidates_do_not_depend_on_generated_translation(self) -> None:
        translation = self.root / "translations.txt"
        translation.write_text(
            "【アリサ】が来た=完全に無関係な訳\n"
            "星見亭=另一个无关译法\n",
            encoding="utf-8",
        )

        candidates = collect_source_candidates_from_text(
            translation.read_text(encoding="utf-8"),
            limit=20,
            minimum_support=1,
            source_language="ja",
        )
        self.assertIn("アリサ", {item.source for item in candidates})
        self.assertIn("星見亭", {item.source for item in candidates})
        for candidate in candidates:
            payload = candidate.as_payload(1)
            self.assertNotIn("existing_translation", payload)
            self.assertTrue(all("translation" not in context for context in candidate.contexts))

    def test_extraction_source_must_be_explicit_upload_or_local_txt(self) -> None:
        self.context.translation_path.parent.mkdir(parents=True, exist_ok=True)
        self.context.translation_path.write_text("自動読込禁止=不能自动读取\n", encoding="utf-8")
        local = self.root / "selected.txt"
        local.write_text("星見亭へ向かった\n", encoding="utf-8")

        upload_name, upload_text = _resolve_extraction_source(
            self.context,
            {"sourceMode": "upload", "uploadedFileName": "chosen.txt", "uploadedText": "アリサが来た"},
        )
        local_name, local_text = _resolve_extraction_source(
            self.context,
            {"sourceMode": "local", "localFilePath": "selected.txt"},
        )

        self.assertEqual(upload_name, "chosen.txt")
        self.assertEqual(upload_text, "アリサが来た")
        self.assertEqual(Path(local_name), local.resolve())
        self.assertEqual(local_text.splitlines(), ["星見亭へ向かった"])
        self.assertNotIn("自動読込禁止", upload_text + local_text)
        with self.assertRaisesRegex(ValueError, "请选择上传 TXT"):
            _resolve_extraction_source(self.context, {})

    def test_source_candidate_collection_has_no_1000_item_default_cap(self) -> None:
        source_text = "\n".join(f"固有名詞{chr(0x4E00 + index)}" for index in range(1_105))
        candidates = collect_source_candidates_from_text(source_text, minimum_support=1)

        self.assertGreaterEqual(len(candidates), 1_100)

    def test_generic_language_policy_extracts_non_japanese_names(self) -> None:
        candidates = collect_source_candidates_from_text(
            "Silver Knight\nMoonlit Harbor\nAether Guild",
            source_language="en",
            language_policy="generic",
        )

        sources = {candidate.source for candidate in candidates}
        self.assertIn("Silver Knight", sources)
        self.assertIn("Moonlit Harbor", sources)
        self.assertIn("Aether Guild", sources)

    def test_auto_policy_does_not_mistake_cjk_only_text_for_japanese(self) -> None:
        candidates = collect_source_candidates_from_text(
            "星河城\n赤月公会",
            source_language="auto",
            language_policy="auto",
        )

        sources = {candidate.source for candidate in candidates}
        self.assertIn("星河城", sources)
        self.assertIn("赤月公会", sources)

    def test_candidate_context_contains_position_and_fuzzy_neighbors(self) -> None:
        candidates = collect_source_candidates_from_text(
            "アルディ\n森の射手\nアルティ\n月影の都ルナリア",
            minimum_support=1,
        )
        selected = next(item for item in candidates if item.source == "アルディ")
        payload = selected.as_payload(1)

        self.assertTrue(any(context.get("before") or context.get("after") for context in payload["contexts"]))
        self.assertTrue(any(context.get("kind") == "fuzzy" for context in payload["contexts"]))

    def test_grouped_extraction_honors_selected_categories(self) -> None:
        from terminology_ai import Candidate

        candidate = Candidate("アリサ", "", support=1, category_hints={"character"})
        response = {
            "categories": {
                "character": [{"source": "アリサ", "confidence": 0.96, "reason": "角色名"}],
                "place": [{"source": "アリサ", "confidence": 0.99, "reason": "错误分类"}],
            }
        }
        with patch("terminology_ai._chat_json", return_value=response) as chat:
            result = extract_terms_with_ai(
                [candidate],
                base_url="https://api.example",
                api_key="test-key",
                model="provider-model",
                categories=["character"],
                additional_instructions="Treat heraldic names as character terms.",
            )

        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["category"], "character")
        self.assertIn("Treat heraldic names", chat.call_args.kwargs["system"])
        self.assertEqual(set(TERM_CATEGORIES), {"character", "place", "item", "organization", "title", "skill", "concept", "other"})

    def test_term_extraction_ignores_ai_target_and_translates_in_separate_pass(self) -> None:
        from terminology_ai import Candidate

        candidate = Candidate("アリサ", "", support=1, contexts=[{"source": "アリサが来た"}])
        responses = iter(
            [
                {"terms": [{"source": "アリサ", "target": "不要的旧译", "confidence": 0.95}]},
                {"terms": [{"source": "アリサ", "target": "艾丽莎"}]},
            ]
        )
        with patch("terminology_ai._chat_json", side_effect=lambda **kwargs: next(responses)) as chat:
            extracted = extract_terms_with_ai(
                [candidate],
                base_url="https://api.example",
                api_key="test-key",
                model="provider-model",
            )
            translated = translate_terms_with_ai(
                extracted,
                base_url="https://api.example",
                api_key="test-key",
                model="provider-model",
                source_language="Japanese",
                target_language="Simplified Chinese",
            )

        self.assertEqual(extracted[0]["target"], "")
        self.assertEqual(translated[0]["target"], "艾丽莎")
        extraction_payload = chat.call_args_list[0].kwargs
        self.assertNotIn("existing_translation", extraction_payload["user"])
        self.assertNotIn("不要的旧译", extraction_payload["user"])

    def test_term_translation_uses_context_and_enforces_canonical_embedded_name(self) -> None:
        term = {
            "source": "森の射手アルド",
            "target": "",
            "category": "character",
            "contexts": [{"before": "森で出会った", "source": "森の射手アルド", "after": "仲間になった"}],
        }
        existing = [{"source": "アルド", "target": "阿尔德", "category": "character", "enabled": True}]
        with patch(
            "terminology_ai._chat_json",
            return_value={"terms": [{"source": term["source"], "target": "森林射手阿尔德。"}]},
        ) as chat:
            result = translate_terms_with_ai(
                [term],
                base_url="https://api.example",
                api_key="test-key",
                model="provider-model",
                source_language="Japanese",
                target_language="Simplified Chinese",
                existing_terms=existing,
                additional_instructions="Use a formal register for titles.",
            )

        request = json.loads(chat.call_args.kwargs["user"])["terms"][0]
        self.assertEqual(request["contexts"], term["contexts"])
        self.assertIn({"source": "アルド", "target": "阿尔德", "category": "character"}, request["required_terms"])
        self.assertIn("Use a formal register", chat.call_args.kwargs["system"])
        self.assertEqual(result[0]["target"], "森林射手阿尔德")

    def test_term_translation_rejects_inconsistent_embedded_name(self) -> None:
        term = {"source": "森の射手アルド", "category": "character", "contexts": []}
        existing = [{"source": "アルド", "target": "阿尔德", "enabled": True}]
        with patch(
            "terminology_ai._chat_json",
            return_value={"terms": [{"source": term["source"], "target": "森林射手阿尔多"}]},
        ):
            result = translate_terms_with_ai(
                [term],
                base_url="https://api.example",
                api_key="test-key",
                model="provider-model",
                source_language="Japanese",
                target_language="Simplified Chinese",
                existing_terms=existing,
            )

        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["target"], "")
        self.assertIn("未通过术语一致性校验", result[0]["reason"])

    def test_write_terms_rejects_semantic_translation_mismatch(self) -> None:
        terms = [
            {"source": "アルド", "target": "阿尔德", "enabled": True},
            {"source": "森の射手アルド", "target": "森林射手阿尔多", "enabled": True},
        ]
        self.assertTrue(is_semantic_embedding(terms[1]["source"], terms[0]["source"]))
        self.assertEqual(len(find_term_consistency_issues(terms)), 1)
        with self.assertRaisesRegex(ValueError, "术语译名不一致"):
            write_terms(self.context, terms)

    def test_consistency_does_not_treat_morphological_katakana_overlap_as_dependency(self) -> None:
        terms = [
            {"source": "スライム", "target": "史莱姆", "enabled": True},
            {"source": "キングスライム", "target": "史莱姆王", "enabled": True},
        ]
        self.assertFalse(is_semantic_embedding("キングスライム", "スライム"))
        self.assertEqual(find_term_consistency_issues(terms), [])

    def test_source_parser_keeps_escaped_equals(self) -> None:
        sources = parse_source_text(r"<b color\=#fff>アリサ</b>=<b color\=#fff>艾丽莎</b>")
        self.assertEqual(len(sources), 1)
        self.assertIn("アリサ", sources[0])

    def test_migration_imports_deepseek_for_terminology(self) -> None:
        self.context.config_path.write_text(
            "[Service]\nEndpoint=QwenMTTranslate\n[QwenMT]\nTerminologyModel=qwen3.6-flash\n",
            encoding="utf-8",
        )
        (self.context.auto_translator / "AutoLLMProfiles.json").write_text(
            json.dumps(
                [
                    {"Name": "qwen", "Model": "qwen-turbo", "URL": "https://qwen.example/v1", "APIKey": "qwen-key"},
                    {"Name": "dpsk", "Model": "deepseek-chat", "URL": "https://api.deepseek.com/v1", "APIKey": "deepseek-key"},
                ]
            ),
            encoding="utf-8",
        )

        result = migrate_legacy_config(self.context)
        ini = IniDocument.load(self.context.config_path)

        self.assertTrue(result["openAiCompatibleProfileMigrated"])
        self.assertEqual(ini.get("TerminologyAI", "BaseUrl"), "https://api.deepseek.com/v1")
        self.assertEqual(ini.get("TerminologyAI", "Model"), "deepseek-chat")
        self.assertEqual(ini.get("TerminologyAI", "APIKey"), "deepseek-key")
        self.assertEqual(ini.get("OpenAICompatible", "BaseUrl"), "https://api.deepseek.com/v1")
        self.assertEqual(ini.get("OpenAICompatible", "Model"), "deepseek-chat")
        self.assertEqual(ini.get("OpenAICompatible", "APIKey"), "deepseek-key")
        self.assertEqual(ini.get("DeepSeekV4", "Model", "missing"), "missing")
        self.assertEqual(ini.get("Service", "Endpoint"), "RealtimeTranslate")
        self.assertEqual(ini.get("RealtimeTranslator", "Provider"), "QwenMT")
        self.assertEqual(ini.get("QwenMT", "TerminologyModel", "missing"), "missing")

    def test_migration_preserves_legacy_provider_values_exactly(self) -> None:
        self.context.config_path.write_text(
            "[Service]\nEndpoint=DeepSeekV4Translate\n"
            "[RealtimeTranslator]\nProvider=DeepSeekV4\n"
            "[DeepSeekV4]\nAPIKey=legacy-key\nBaseUrl=https://legacy.example/v1\n"
            "Model=vendor-custom-model\nTemperature=1.3\nMaxTokens=4096\n",
            encoding="utf-8",
        )

        migrate_legacy_config(self.context)
        ini = IniDocument.load(self.context.config_path)

        self.assertEqual(ini.get("RealtimeTranslator", "Provider"), "OpenAICompatible")
        self.assertEqual(ini.get("OpenAICompatible", "APIKey"), "legacy-key")
        self.assertEqual(ini.get("OpenAICompatible", "BaseUrl"), "https://legacy.example/v1")
        self.assertEqual(ini.get("OpenAICompatible", "Model"), "vendor-custom-model")
        self.assertEqual(ini.get("OpenAICompatible", "Temperature"), "1.3")
        self.assertEqual(ini.get("OpenAICompatible", "MaxTokens"), "4096")
        self.assertEqual(ini.get("DeepSeekV4", "APIKey", "missing"), "missing")

    def test_state_falls_back_when_new_provider_section_is_empty(self) -> None:
        self.context.config_path.write_text(
            "[RealtimeTranslator]\nProvider=DeepSeekV4\n"
            "[OpenAICompatible]\nAPIKey=\nBaseUrl=\nModel=\n"
            "[DeepSeekV4]\nAPIKey=legacy-key\nBaseUrl=https://legacy.example/v1\nModel=legacy-model\n",
            encoding="utf-8",
        )

        state = get_state(self.context)

        self.assertEqual(state["realtime"]["provider"], "OpenAICompatible")
        self.assertEqual(state["openAiCompatible"]["baseUrl"], "https://legacy.example/v1")
        self.assertEqual(state["openAiCompatible"]["model"], "legacy-model")
        self.assertTrue(state["openAiCompatible"]["apiKeyConfigured"])

    def test_save_switches_provider_and_caps_concurrency(self) -> None:
        payload = {
            "realtime": {
                "provider": "OpenAICompatible",
                "domainPrompt": "Canonical glossary for this game.",
                "maxConcurrency": 2048,
                "maxRetries": 10,
                "maxConsecutiveErrors": 1024,
                "maxTermsPerRequest": 48,
                "useTerminology": True,
            },
            "qwen": {
                "baseUrl": "https://dashscope.example/v1",
                "model": "qwen-mt-flash",
                "temperature": 0.1,
                "maxTokens": 2048,
                "seed": 42,
            },
            "openAiCompatible": {
                "baseUrl": "https://provider.example/v1",
                "model": "provider-model",
                "apiKey": "compatible-realtime-key",
                "temperature": 0.2,
                "maxTokens": 2048,
                "useJsonMode": True,
            },
            "terminologyAi": {
                "baseUrl": "https://provider.example/v1",
                "model": "provider-model",
                "useJsonMode": False,
            },
            "general": {"language": "zh_cn", "fromLanguage": "ja", "frameworks": {}},
        }

        save_settings(self.context, payload)
        ini = IniDocument.load(self.context.config_path)
        state = get_state(self.context)

        self.assertEqual(ini.get("Service", "Endpoint"), "RealtimeTranslate")
        self.assertEqual(ini.get("RealtimeTranslator", "Provider"), "OpenAICompatible")
        self.assertEqual(ini.get("OpenAICompatible", "Model"), "provider-model")
        self.assertEqual(ini.get("OpenAICompatible", "UseJsonMode"), "True")
        self.assertEqual(ini.get("TerminologyAI", "UseJsonMode"), "False")
        self.assertEqual(ini.get("RealtimeTranslator", "MaxConcurrency"), "1024")
        self.assertEqual(ini.get("RealtimeTranslator", "MaxRetries"), "10")
        self.assertEqual(ini.get("RealtimeTranslator", "MaxConsecutiveErrors"), "1024")
        self.assertEqual(state["realtime"]["maxRetries"], 10)
        self.assertEqual(state["realtime"]["maxConsecutiveErrors"], 1024)
        self.assertEqual(state["realtime"]["provider"], "OpenAICompatible")
        self.assertEqual(state["openAiCompatible"]["apiKeyHint"], "com**********key")

    def test_openai_compatible_json_request_uses_standard_fields(self) -> None:
        response = {"choices": [{"message": {"content": '{"terms":[]}'}}]}
        with patch("terminology_ai._post_json", return_value=response) as post:
            parsed = _chat_json(
                base_url="https://provider.example/v1",
                api_key="test-key",
                model="provider-model",
                system="Return JSON.",
                user='{"candidates":[]}',
            )

        body = post.call_args.args[2]
        self.assertEqual(parsed, {"terms": []})
        self.assertEqual(body["response_format"], {"type": "json_object"})
        self.assertNotIn("thinking", body)
        self.assertNotIn("enable_thinking", body)

        with patch("terminology_ai._post_json", return_value=response) as post_without_json_mode:
            _chat_json(
                base_url="https://provider.example/v1",
                api_key="test-key",
                model="provider-model",
                system="Return JSON.",
                user='{"candidates":[]}',
                use_json_mode=False,
            )
        self.assertNotIn("response_format", post_without_json_mode.call_args.args[2])

    def test_openai_compatible_translation_request_has_no_vendor_params(self) -> None:
        body = build_openai_compatible_translation_body(
            model="provider-model",
            source="Japanese",
            target="Chinese",
            text="「アリサ」は星見亭へ向かった。",
            terms=[{"source": "アリサ", "target": "艾丽莎", "enabled": True}],
            domain_prompt="Dark fantasy RPG.",
        )

        self.assertEqual(body["model"], "provider-model")
        self.assertNotIn("thinking", body)
        self.assertEqual(body["temperature"], 0.2)
        self.assertIn('"target":"艾丽莎"', body["messages"][0]["content"])
        self.assertEqual(body["response_format"], {"type": "json_object"})
        self.assertEqual(json.loads(body["messages"][1]["content"]), {"source_text": "「アリサ」は星見亭へ向かった。"})
        self.assertIn("translation", body["messages"][0]["content"])
        self.assertIn("Never output reasoning", body["messages"][0]["content"])
        self.assertIn("immutable inline-formatting token", body["messages"][0]["content"])
        self.assertIn("not semantic boundaries", body["messages"][0]["content"])
        self.assertIn("binding constraints", body["messages"][0]["content"])
        self.assertIn("Never transliterate grammatical", body["messages"][0]["content"])
        self.assertIn("never explain their linguistic function", body["messages"][0]["content"])
        self.assertNotIn("translation_options", body)
        self.assertNotIn("seed", body)

    def test_openai_compatible_translation_extracts_only_structured_translation(self) -> None:
        response = {"choices": [{"message": {"content": '{"translation":"艾丽莎之剑(首次获得)"}'}}]}
        with patch("terminology_ai._post_json", return_value=response):
            result = test_openai_compatible_translation(
                base_url="https://provider.example/v1",
                api_key="test-key",
                model="provider-model",
                source="Japanese",
                target="Chinese",
                text="アリサの剣(初回入手)",
                terms=[{"source": "アリサ", "target": "艾丽莎", "enabled": True}],
                domain_prompt="Dark fantasy RPG.",
            )

        self.assertEqual(result, "艾丽莎之剑(首次获得)")

    def test_alignment_candidates_only_include_missing_glossary_targets(self) -> None:
        translation = self.root / "translations.txt"
        translation.write_text(
            "アリサは星見亭へ向かった=艾丽莎前往了观星亭\n"
            "アリサは星見亭へ向かった=她前往了观星亭\n"
            "決定=确定\n",
            encoding="utf-8",
        )
        terms = [
            {"source": "アリサ", "target": "艾丽莎", "enabled": True},
            {"source": "星見亭", "target": "观星亭", "enabled": True},
        ]

        candidates, total = collect_alignment_candidates(translation, terms, limit=20)

        self.assertEqual(total, 1)
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0].line_number, 2)
        self.assertEqual([term.source for term in candidates[0].required_terms], ["アリサ"])

    def test_alignment_detects_particle_pollution_without_glossary(self) -> None:
        translation = self.root / "translations.txt"
        translation.write_text(
            "報酬を得た=<size\\=24>4</size>を（附属名词或动词的助词）<color\\=#FFFF00>一万G</color>\n",
            encoding="utf-8",
        )

        candidates, total = collect_alignment_candidates(translation, [], limit=20)

        self.assertEqual(total, 1)
        self.assertEqual({issue for item in candidates for issue in item.issue_types}, {"particle-explanation", "untranslated-particle"})

    def test_alignment_detects_rich_text_semantic_boundary_artifacts(self) -> None:
        translation = self.root / "translations.txt"
        translation.write_text(
            "<size\\=24><color\\=#FFFF00>4</color></size>ゲット！="
            "<size\\=24><color\\=#FFFF00>4</color></size>获得！\n"
            "<size\\=24><color\\=#FFFF00>アリサ</color></size>がやられた！="
            "<size\\=24><color\\=#FFFF00>艾丽莎</color></size>被打败了！\n"
            "<color\\=#AAFFFF>ミレイ</color>が範囲攻撃の体勢に入った！="
            "<color\\=#AAFFFF>米蕾</color>进入了范围攻击姿势！\n"
            "<color\\=#44FFFF>『薬』</color>が売れ、<size\\=24>4G</size>が入った！="
            "售出<color\\=#44FFFF>『药』</color>，获得<size\\=24>4G</size>！\n"
            "<color\\=#aaffff>スライム</color>が<color\\=#aaffff>4</color>体出現した！="
            "<color\\=#aaffff>史莱姆</color>的<color\\=#aaffff>4</color>出现了！\n",
            encoding="utf-8",
        )

        candidates, total = collect_alignment_candidates(translation, [], limit=20)

        self.assertEqual(total, 2)
        self.assertEqual([item.line_number for item in candidates], [1, 5])
        self.assertTrue(all(item.issue_types == ("rich-text-semantic-boundary",) for item in candidates))

    def test_alignment_prompt_allows_balanced_tag_span_movement(self) -> None:
        candidate = AlignmentCandidate(
            line_number=1,
            source="<size\\=24><color\\=#FFFF00>4</color></size>ゲット！",
            current_translation="<size\\=24><color\\=#FFFF00>4</color></size>获得！",
            required_terms=(),
            issue_types=("rich-text-semantic-boundary",),
        )
        response = {
            "items": [
                {
                    "id": 1,
                    "translation": "获得了[[[XUAT_TAG_0000]]][[[XUAT_TAG_0001]]]4[[[XUAT_TAG_0002]]][[[XUAT_TAG_0003]]]！",
                    "confidence": 0.98,
                    "reason": "按中文语序移动完整标签块",
                }
            ]
        }
        with patch("translation_alignment._chat_json", return_value=response) as chat:
            result = align_candidates_with_ai(
                [candidate],
                base_url="https://provider.example/v1",
                api_key="test-key",
                model="provider-model",
                additional_instructions="Keep battle notices concise.",
            )

        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["translation"], "获得了<size\\=24><color\\=#FFFF00>4</color></size>！")
        self.assertIn("不是语义边界", chat.call_args.kwargs["system"])
        self.assertIn("Keep battle notices concise", chat.call_args.kwargs["system"])
        request = json.loads(chat.call_args.kwargs["user"])
        self.assertIn("[[[XUAT_TAG_0000]]]", request["items"][0]["source"])
        self.assertNotIn("<size\\=24>", request["items"][0]["source"])

    def test_alignment_creates_backup_before_candidate_scan(self) -> None:
        self.context.translation_path.parent.mkdir(parents=True, exist_ok=True)
        self.context.translation_path.write_text("決定=确定\n", encoding="utf-8")

        class Jobs:
            def __init__(self) -> None:
                self.updates = []

            def update(self, identifier, **kwargs) -> None:
                self.updates.append((identifier, kwargs))

        jobs = Jobs()
        handler = object.__new__(ConfiguratorHandler)
        handler.server = SimpleNamespace(context=self.context, jobs=jobs)

        def inspect_after_backup(path, terms, *, limit):
            backups = list((self.context.auto_translator / "TranslationBackups").glob("*.pre-alignment.txt"))
            self.assertEqual(len(backups), 1)
            self.assertEqual(backups[0].read_text(encoding="utf-8"), "決定=确定\n")
            return [], 0

        with patch("configurator.collect_alignment_candidates", side_effect=inspect_after_backup):
            handler._run_alignment("job-1", {})

        self.assertEqual(jobs.updates[-1][1]["status"], "completed")
        self.assertTrue(jobs.updates[-1][1]["meta"]["backup"].endswith(".pre-alignment.txt"))

    def test_backup_helper_copies_original_cache(self) -> None:
        translation = self.root / "translations.txt"
        translation.write_text("アリサ=旧译\n", encoding="utf-8")
        backup = backup_translation_cache(translation, self.root / "backups")
        translation.write_text("アリサ=艾丽莎\n", encoding="utf-8")

        self.assertEqual(backup.read_text(encoding="utf-8"), "アリサ=旧译\n")

    def test_alignment_ai_rejects_missing_terms_and_preserves_tokens(self) -> None:
        candidate = AlignmentCandidate(
            line_number=4,
            source="【アリサ】が来た<size\\=24>1</size>",
            current_translation="【她】来了<size\\=24>1</size>",
            required_terms=(GlossaryTerm("アリサ", "艾丽莎"),),
        )
        response = {
            "items": [
                {
                    "id": 1,
                    "translation": "【艾丽莎】来了[[[XUAT_TAG_0000]]]1[[[XUAT_TAG_0001]]]",
                    "confidence": 0.94,
                    "reason": "固定角色名",
                },
                {"id": 2, "translation": "她来了", "confidence": 0.99},
            ]
        }
        with patch("translation_alignment._chat_json", return_value=response):
            result = align_candidates_with_ai(
                [candidate],
                base_url="https://provider.example/v1",
                api_key="test-key",
                model="provider-model",
            )

        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["translation"], "【艾丽莎】来了<size\\=24>1</size>")

    def test_apply_alignment_preserves_bom_and_reports_conflict(self) -> None:
        translation = self.root / "translations.txt"
        translation.write_bytes("\ufeffアリサ=<b color\\=#fff>她</b>\r\n星見亭=旧译\r\n".encode("utf-8"))
        backup_dir = self.root / "backups"

        result = apply_alignment_changes(
            translation,
            [
                {
                    "lineNumber": 1,
                    "source": "アリサ",
                    "currentTranslation": "<b color\\=#fff>她</b>",
                    "translation": "<b color\\=#fff>艾丽莎</b>",
                    "requiredTerms": [{"source": "アリサ", "target": "艾丽莎"}],
                },
                {
                    "lineNumber": 2,
                    "source": "星見亭",
                    "currentTranslation": "不是当前内容",
                    "translation": "观星亭",
                    "requiredTerms": [{"source": "星見亭", "target": "观星亭"}],
                },
            ],
            backup_dir,
        )

        self.assertEqual(result["applied"], 1)
        self.assertEqual(len(result["conflicts"]), 1)
        raw = translation.read_bytes()
        self.assertTrue(raw.startswith(b"\xef\xbb\xbf"))
        self.assertIn("<b color\\=#fff>艾丽莎</b>".encode("utf-8"), raw)
        self.assertEqual(len(list(backup_dir.glob("*.terminology-alignment.txt"))), 1)


if __name__ == "__main__":
    unittest.main()
