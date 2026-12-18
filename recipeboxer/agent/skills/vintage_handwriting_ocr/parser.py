"""Parsing and normalization logic for vintage handwritten recipe cards."""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple, Union

from recipeboxer.models.recipe import IngredientLine, Recipe, RecipeSchema, Step


# Unicode vulgar fraction mappings
UNICODE_FRACTION_MAP: Dict[str, str] = {
    "½": "1/2",
    "⅓": "1/3",
    "⅔": "2/3",
    "¼": "1/4",
    "¾": "3/4",
    "⅕": "1/5",
    "⅖": "2/5",
    "⅗": "3/5",
    "⅘": "4/5",
    "⅙": "1/6",
    "⅚": "5/6",
    "⅛": "1/8",
    "⅜": "3/8",
    "⅝": "5/8",
    "⅞": "7/8",
}

# Archaic unit replacements
ARCHAIC_UNIT_PATTERNS: List[Tuple[re.Pattern, str]] = [
    (re.compile(r"\b(?:(?:a|an)\s+)?(?:piece|lump|pat|knob|chunk)?\s*(?:of\s+)?butter\s+(?:the\s+)?size\s+of\s+an?\s+egg\b", re.IGNORECASE), "1/4 cup butter (size of an egg)"),
    (re.compile(r"\b(?:(?:a|an)\s+)?(?:piece|lump|pat|knob|chunk)?\s*(?:of\s+)?butter\s+(?:the\s+)?size\s+of\s+a\s+walnut\b", re.IGNORECASE), "2 tbsp butter (size of a walnut)"),
    (re.compile(r"\b(?:(?:a|an)\s+)?(?:piece|lump|pat|knob|chunk)?\s*(?:of\s+)?butter\s+(?:the\s+)?size\s+of\s+a\s+hazelnut\b", re.IGNORECASE), "1 tsp butter (size of a hazelnut)"),
    (re.compile(r"\b(?:(?:a|an)\s+)?(?:piece|lump|pat|knob|chunk)?\s*(?:of\s+)?butter\s+(?:the\s+)?size\s+of\s+a\s+pea\b", re.IGNORECASE), "1/2 tsp butter (size of a pea)"),
    (re.compile(r"\b(?:(?:a|an)\s+)?(?:piece|lump|pat|knob|chunk)?\s*(?:of\s+)?butter\s+(?:the\s+)?size\s+of\s+a\s+hickory\s+nut\b", re.IGNORECASE), "1 1/2 tbsp butter (size of a hickory nut)"),
    (re.compile(r"\boleo(?:margarine)?\b", re.IGNORECASE), "oleomargarine (butter)"),
    (re.compile(r"\bsaleratus\b", re.IGNORECASE), "baking soda (saleratus)"),
    (re.compile(r"\bsweet\s+milk\b", re.IGNORECASE), "whole milk (sweet milk)"),
    (re.compile(r"\bsour\s+milk\b", re.IGNORECASE), "buttermilk (sour milk)"),
    (re.compile(r"\b(?:(a|an|one|\d+(?:/\d+)?|\d+\s+\d+/\d+)\s+)?(gills?)\b(?!\s*\([^)]*cup\))", re.IGNORECASE), lambda m: f"{m.group(1)} {m.group(2)} (1/2 cup)" if m.group(1) else f"{m.group(2)} (1/2 cup)"),
    (re.compile(r"\b(?:(a|an|one|\d+(?:/\d+)?|\d+\s+\d+/\d+)\s+)?(pecks?)\b(?!\s*\([^)]*gal\))", re.IGNORECASE), lambda m: f"{m.group(1)} {m.group(2)} (2 gal)" if m.group(1) else f"{m.group(2)} (2 gal)"),
    (re.compile(r"\b(?:(a|an|one|\d+(?:/\d+)?|\d+\s+\d+/\d+)\s+)?(teacups?)\b(?!\s*\([^)]*cup\))", re.IGNORECASE), lambda m: f"{m.group(1)} {m.group(2)} (3/4 cup)" if m.group(1) else f"{m.group(2)} (3/4 cup)"),
    (re.compile(r"\b(?:(a|an|one|\d+(?:/\d+)?|\d+\s+\d+/\d+)\s+)?(wineglass(?:es)?)\b(?!\s*\([^)]*cup\))", re.IGNORECASE), lambda m: f"{m.group(1)} {m.group(2)} (1/4 cup)" if m.group(1) else f"{m.group(2)} (1/4 cup)"),
    (re.compile(r"\b(?:(a|an|one|\d+(?:/\d+)?|\d+\s+\d+/\d+)\s+)?(tumblers?)\b(?!\s*\([^)]*cup\))", re.IGNORECASE), lambda m: f"{m.group(1)} {m.group(2)} (1 cup)" if m.group(1) else f"{m.group(2)} (1 cup)"),
    (re.compile(r"\b(?:(a|an|one|\d+(?:/\d+)?|\d+\s+\d+/\d+)\s+)?(drams?|drachms?)\b(?!\s*\([^)]*oz\))", re.IGNORECASE), lambda m: f"{m.group(1)} {m.group(2)} (1/8 oz)" if m.group(1) else f"{m.group(2)} (1/8 oz)"),
    (re.compile(r"\b(?:(a|an|one|\d+(?:/\d+)?|\d+\s+\d+/\d+)\s+)?(scruples?)\b(?!\s*\([^)]*oz\))", re.IGNORECASE), lambda m: f"{m.group(1)} {m.group(2)} (1/24 oz)" if m.group(1) else f"{m.group(2)} (1/24 oz)"),
]

# Shorthand abbreviation replacements
ABBREVIATION_PATTERNS: List[Tuple[re.Pattern, str]] = [
    # Pound symbol '#' after a quantity, excluding can sizes like '#2 can' or '#303 can'
    (re.compile(r"(\b\d+\s+\d+/\d+|\b\d+/\d+|\b\d+(?:\.\d+)?)\s*#(?!\d)(?=\s|$|,|;)"), r"\1 lb"),
    # Hyphenated or period-separated quantity-unit pairs like '1-lb.', '1. lb.', '2-oz.', '1/2-cup'
    # (preserves numeric ranges like '1-2 cups' and decimals like '1.5 cups')
    (
        re.compile(
            r"(\b\d+\s+\d+/\d+|\b\d+/\d+|\b\d+(?:\.\d+)?)(?:\s*-\s*|\.\s+)"
            r"(lbs?|pounds?|ozs?|ounces?|cups?|tsps?|teaspoons?|tbsps?|tablespoons?|pts?|pints?|qts?|quarts?|pkgs?|packages?|cans?|sticks?|g|kg|ml)\.?(?=\s|$|,|;)",
            re.IGNORECASE,
        ),
        r"\1 \2",
    ),
    # Spaced/dotted tablespoon variants like 'T. B. P.', 'T.B.P.', 'T. B. S.'
    (re.compile(r"\bt\.?\s*b\.?\s*(?:s\.?p?|p)\.?(?=\s|$|,|;)", re.IGNORECASE), "tbsp"),
    # Multi-character tablespoon variants (before single-letter 'T')
    (re.compile(r"\btable\s*sp(?:oon)?s?\.?(?=\s|$|,|;)", re.IGNORECASE), "tbsp"),
    (re.compile(r"\btable\s+s\.?(?=\s|$|,|;)", re.IGNORECASE), "tbsp"),
    (re.compile(r"\b(?:tbsps?|tbs|tblsps?|tbls|tbl)\.?(?=\s|$|,|;)", re.IGNORECASE), "tbsp"),
    (re.compile(r"(\b\d+\s+\d+/\d+|\b\d+/\d+|\b\d+(?:\.\d+)?)\s*tb\.?(?=\s|$|,|;)", re.IGNORECASE), r"\1 tbsp"),
    # Multi-character teaspoon variants (preserving 'teacups', 'herbal teas', 'cup of tea.')
    (re.compile(r"\btea\s*sp(?:oon)?s?\.?(?=\s|$|,|;)", re.IGNORECASE), "tsp"),
    (re.compile(r"\btea\s+s\.?(?=\s|$|,|;)", re.IGNORECASE), "tsp"),
    (re.compile(r"\bteas\.(?=\s|$|,|;)", re.IGNORECASE), "tsp"),
    (re.compile(r"(\b\d+\s+\d+/\d+|\b\d+/\d+|\b\d+(?:\.\d+)?)\s*teas(?=\s+[a-zA-Z])", re.IGNORECASE), r"\1 tsp"),
    (re.compile(r"(\b\d+\s+\d+/\d+|\b\d+/\d+|\b\d+(?:\.\d+)?)\s*tea\.(?=\s|$|,|;)", re.IGNORECASE), r"\1 tsp"),
    (
        re.compile(
            r"(\b\d+\s+\d+/\d+|\b\d+/\d+|\b\d+(?:\.\d+)?)\s+tea"
            r"(?=\s+(?!bags?\b|balls?\b|leaves?\b|leaf\b|towels?\b|cloths?\b|cakes?\b|biscuits?\b|breads?\b|strainers?\b|pots?\b|kettles?\b|cups?\b|spoons?\b)[a-zA-Z])",
            re.IGNORECASE,
        ),
        r"\1 tsp",
    ),
    (re.compile(r"(\b\d+\s+\d+/\d+|\b\d+/\d+|\b\d+(?:\.\d+)?)\s*ts\.?(?=\s|$|,|;)", re.IGNORECASE), r"\1 tsp"),
    # Single-letter case-sensitive culinary shorthand
    (re.compile(r"(\b\d+\s+\d+/\d+|\b\d+/\d+|\b\d+(?:\.\d+)?)\s*T\.?(?=\s|$|,|;)"), r"\1 tbsp"),
    (re.compile(r"(\b\d+\s+\d+/\d+|\b\d+/\d+|\b\d+(?:\.\d+)?)\s*t\.?(?=\s|$|,|;)"), r"\1 tsp"),
    (re.compile(r"(\b\d+\s+\d+/\d+|\b\d+/\d+|\b\d+(?:\.\d+)?)\s*C\.?(?=\s|$|,|;)"), r"\1 cup"),
    (re.compile(r"\bpkgs?\.?(?=\s|$|,|;)", re.IGNORECASE), "pkg"),
    (re.compile(r"\bpts?\.?(?=\s|$|,|;)", re.IGNORECASE), "pint"),
    (re.compile(r"\bqts?\.?(?=\s|$|,|;)", re.IGNORECASE), "quart"),
    (re.compile(r"\bozs?\.?(?=\s|$|,|;)", re.IGNORECASE), "oz"),
    (re.compile(r"\blbs?\.?(?=\s|$|,|;)", re.IGNORECASE), "lb"),
    (re.compile(r"\bc\.(?=\s|$|,|;)", re.IGNORECASE), "cup"),
]


def normalize_fractions(text: str) -> str:
    """Normalizes Unicode vulgar fractions and composite mixed fractions into standard ASCII.

    Examples:
        '½ cup' -> '1/2 cup'
        '1½ cups' -> '1 1/2 cups'
        '1-1/2 cups' -> '1 1/2 cups'
        '¾ tsp' -> '3/4 tsp'
    """
    if not text:
        return ""

    # Standardize unicode fraction slashes and division slashes
    text = text.replace("\u2044", "/").replace("\u2215", "/")

    # Replace mixed number patterns like '1½' -> '1 1/2'
    for u_char, ascii_frac in UNICODE_FRACTION_MAP.items():
        # Digit followed immediately by fraction
        text = re.sub(rf"(\d+){u_char}", rf"\1 {ascii_frac}", text)
        # Standalone fraction
        text = text.replace(u_char, ascii_frac)

    # Normalize multiple spaces around fractions first
    text = re.sub(r"(\d+)\s+/\s+(\d+)", r"\1/\2", text)

    # Convert hyphenated mixed numbers like '1-1/2' or '1 - 1/2' -> '1 1/2'
    # Use negative lookbehind (?<!/) to preserve fraction ranges like '1/4 - 1/2 tsp'
    text = re.sub(r"(?<!/)\b(\d+)\s*-\s*(\d+/\d+)", r"\1 \2", text)

    text = re.sub(r"\s+", " ", text).strip()
    return text


def normalize_archaic_units(text: str) -> str:
    """Normalizes historical culinary terms, shorthand units, and archaic volume words.

    Examples:
        '1/4 cup oleo' -> '1/4 cup oleomargarine (butter)'
        '1 tsp saleratus' -> '1 tsp baking soda (saleratus)'
        'butter size of an egg' -> '1/4 cup butter (size of an egg)'
        '2 T sugar' -> '2 tbsp sugar'
        '1 t vanilla' -> '1 tsp vanilla'
    """
    if not text:
        return ""

    normalized = normalize_fractions(text)

    # Apply archaic unit replacements
    for pattern, replacement in ARCHAIC_UNIT_PATTERNS:
        normalized = pattern.sub(replacement, normalized)

    # Apply abbreviation patterns
    for pattern, replacement in ABBREVIATION_PATTERNS:
        normalized = pattern.sub(replacement, normalized)

    return normalized


def get_vintage_handwriting_prompt() -> str:
    """Returns specialized prompt instructions for vintage cursive handwriting."""
    return """You are a master culinary paleographer specializing in 19th and 20th-century American cursive handwriting.
Transcribe this recipe card with deep attention to historical handwriting nuances:

1. PALEO-TRANSCRIPTION RULES:
- Distinguish 'T' (Tablespoon / tbsp) vs 't' (teaspoon / tsp).
- Standardize all fractions to ASCII format (1/8, 1/4, 1/3, 1/2, 2/3, 3/4).
- Expand historical terms: 'oleo' (oleomargarine/butter), 'saleratus' (baking soda), 'sweet milk' (whole milk).
- Convert archaic butter measurements ('butter size of an egg' -> 1/4 cup butter, 'size of a walnut' -> 2 tbsp).
- Disambiguate cursive letterforms ('r' vs 'v', 'n' vs 'u', 'S' vs 'L').

2. TITLE INFERENCE & GUESSING:
- If the card has a clearly stated title, extract it cleanly without modification.
- If the recipe has NO stated title, or if the title is missing, torn, illegible, or inferred from ingredients/context: infer the most descriptive title (e.g. 'Rustic Peach Cobbler') and ALWAYS append the suffix ' [GUESS]' (e.g. 'Rustic Peach Cobbler [GUESS]') to clearly flag it for user verification.

3. ANECDOTE, STORY & METADATA PRESERVATION:
- Extract family stories, personal memories, handwritten marginalia (e.g., 'Cousin Maeve\\'s birthday gathering 1931', 'Great for parish picnics'), vintage dates, and occasion notes into the 'description' field.
- Extract author attribution, vintage dates, handwritten signatures, and heirloom provenance into 'source_notes'.
- STRICT ISOLATION: NEVER place family stories, personal anecdotes, or marginalia into the 'ingredients' list or 'directions' steps — keep ingredients and directions strictly confined to culinary measurements, ingredients, and sequential preparation/cooking steps.

4. FORMATTING REQUIREMENTS:
- Separate multi-ingredient lines into distinct individual ingredient strings.
- Format directions sequentially with clear '1. ', '2. ', '3. ' step numbering.
- Preserve card author, dates, and historical attribution in 'source_notes'.

    Respond strictly with valid JSON conforming to the RecipeSchema.
    """


def normalize_ingredient_line(line: IngredientLine) -> IngredientLine:
    """Post-processes an IngredientLine by updating normalized_* fields while preserving original_text."""
    source_text = line.original_text or line.item or ""
    norm_text = normalize_archaic_units(source_text)
    return line.model_copy(update={"normalized_text": norm_text})


def normalize_step(step: Step) -> Step:
    """Post-processes a Step by updating normalized_text while preserving original_text."""
    source_text = step.original_text or step.text or ""
    norm_text = normalize_archaic_units(source_text)
    return step.model_copy(update={"normalized_text": norm_text})


def normalize_recipe_fields(recipe: Recipe) -> Recipe:
    """Post-processes recipe ingredients and steps, writing only to normalized_* fields.

    Leaves original_text bit-for-bit verbatim.
    """
    new_sections = []
    for sec in recipe.sections:
        new_ings = [normalize_ingredient_line(ing) for ing in sec.ingredients]
        new_steps = [normalize_step(st) for st in sec.steps]
        new_sections.append(sec.model_copy(update={"ingredients": new_ings, "steps": new_steps}))
    return recipe.model_copy(update={"sections": new_sections})

