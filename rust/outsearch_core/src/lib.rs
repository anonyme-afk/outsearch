//! outsearch_core — optional Rust acceleration for outsearch.
//!
//! Three pure, isolated functions (no I/O, no global state):
//!   * `clean_html(html)`      — strips scripts/styles/navigation/ad-like nodes,
//!                                returns clean text (fast, low memory).
//!   * `bm25_scores(...)`      — BM25 scores for a list of documents.
//!   * `dedupe_indices(...)`   — near-duplicate detection via character n-gram
//!                                Jaccard similarity (fast pre-filter for Python).
//!   * `chunk_text(...)`       — sentence-aware chunking with overlap.
//!
//! Python keeps orchestration, HTTP, MCP and asyncio; this crate is optional and
//! `outsearch/rust_accel.py` falls back to pure Python when it is not built.

use pyo3::prelude::*;
use regex::Regex;
use std::collections::{HashMap, HashSet};

const STOPWORDS: &[&str] = &[
    "a", "an", "and", "are", "as", "at", "be", "by", "for", "from", "has", "have", "in", "is",
    "it", "its", "of", "on", "or", "that", "the", "to", "was", "were", "will", "with", "this",
    "these", "those", "le", "la", "les", "un", "une", "des", "de", "du", "et", "ou", "en", "dans",
    "pour", "par", "sur", "avec", "sans", "ce", "cette", "ces", "est", "sont", "que", "qui",
];

fn is_stopword(word: &str) -> bool {
    STOPWORDS.contains(&word)
}

fn tokenize(text: &str) -> Vec<String> {
    let mut tokens = Vec::new();
    let mut current = String::new();
    for ch in text.chars() {
        if ch.is_alphanumeric() || ch == '\'' || ch == '_' {
            current.extend(ch.to_lowercase());
        } else if !current.is_empty() {
            if !is_stopword(&current) && current.chars().count() > 1 {
                tokens.push(current.clone());
            }
            current.clear();
        }
    }
    if !current.is_empty() && !is_stopword(&current) && current.chars().count() > 1 {
        tokens.push(current);
    }
    tokens
}

/// BM25 scores for each document (k1, b configurable).
#[pyfunction]
#[pyo3(signature = (query, documents, k1 = 1.2, b = 0.75))]
fn bm25_scores(query: &str, documents: Vec<String>, k1: f64, b: f64) -> Vec<f64> {
    let query_terms = tokenize(query);
    let n_docs = documents.len();
    if n_docs == 0 {
        return Vec::new();
    }
    if query_terms.is_empty() {
        return vec![0.0; n_docs];
    }
    let tokenized: Vec<Vec<String>> = documents.iter().map(|d| tokenize(d)).collect();
    let mut doc_freq: HashMap<String, usize> = HashMap::new();
    for tokens in &tokenized {
        let unique: HashSet<&String> = tokens.iter().collect();
        for term in unique {
            *doc_freq.entry(term.clone()).or_insert(0) += 1;
        }
    }
    let total_len: usize = tokenized.iter().map(|t| t.len()).sum();
    let avgdl = (total_len as f64 / n_docs as f64).max(1e-9);
    let mut scores = Vec::with_capacity(n_docs);
    for tokens in &tokenized {
        let mut tf: HashMap<&str, usize> = HashMap::new();
        for token in tokens {
            *tf.entry(token.as_str()).or_insert(0) += 1;
        }
        let dl = tokens.len() as f64;
        let mut score = 0.0;
        for term in &query_terms {
            let freq = *tf.get(term.as_str()).unwrap_or(&0) as f64;
            if freq == 0.0 {
                continue;
            }
            let df = *doc_freq.get(term).unwrap_or(&0) as f64;
            let idf = (1.0 + (n_docs as f64 - df + 0.5) / (df + 0.5)).ln();
            let denom = freq + k1 * (1.0 - b + b * dl / avgdl);
            score += idf * (freq * (k1 + 1.0)) / denom.max(1e-9);
        }
        scores.push(score);
    }
    scores
}

/// Character n-gram Jaccard similarity in [0, 1].
fn jaccard_ngrams(a: &str, b: &str, n: usize) -> f64 {
    if a.is_empty() || b.is_empty() {
        return 0.0;
    }
    if a == b {
        return 1.0;
    }
    let grams = |s: &str| -> HashSet<String> {
        let chars: Vec<char> = s.chars().collect();
        if chars.len() < n {
            return HashSet::from([s.to_string()]);
        }
        (0..=chars.len() - n)
            .map(|i| chars[i..i + n].iter().collect::<String>())
            .collect()
    };
    let ga = grams(a);
    let gb = grams(b);
    if ga.is_empty() || gb.is_empty() {
        return 0.0;
    }
    let inter = ga.intersection(&gb).count() as f64;
    let union = ga.union(&gb).count() as f64;
    if union == 0.0 { 0.0 } else { inter / union }
}

/// Return indices of near-duplicate texts (keeps the first occurrence).
#[pyfunction]
#[pyo3(signature = (texts, threshold = 0.88, ngram = 4))]
fn dedupe_indices(texts: Vec<String>, threshold: f64, ngram: usize) -> Vec<usize> {
    let mut kept: Vec<usize> = Vec::new();
    let mut kept_norm: Vec<String> = Vec::new();
    for (index, text) in texts.iter().enumerate() {
        let norm: String = text
            .split_whitespace()
            .collect::<Vec<_>>()
            .join(" ")
            .to_lowercase();
        let mut duplicate = false;
        for existing in &kept_norm {
            if jaccard_ngrams(&norm, existing, ngram) >= threshold {
                duplicate = true;
                break;
            }
        }
        if !duplicate {
            kept.push(index);
            kept_norm.push(norm);
        }
    }
    kept
}

/// Strip tags/comments, scripts, styles and normalise whitespace.
#[pyfunction]
fn clean_html(html: &str) -> String {
    let script_re = Regex::new(r"(?is)<(script|style|noscript|template|svg|canvas|iframe)[^>]*>.*?</(script|style|noscript|template|svg|canvas|iframe)>").unwrap();
    let comment_re = Regex::new(r"(?s)<!--.*?-->").unwrap();
    let tag_re = Regex::new(r"(?s)<[^>]+>").unwrap();
    let space_re = Regex::new(r"[ \t\r\f\v]+").unwrap();
    let newline_re = Regex::new(r"\n\s*\n+").unwrap();
    let entity_re = Regex::new(r"&(nbsp|amp|lt|gt|quot|#39|apos);").unwrap();

    let mut text = script_re.replace_all(html, " ").to_string();
    text = comment_re.replace_all(&text, " ").to_string();
    // Block-level tags become newlines before stripping.
    let block_re = Regex::new(r"(?i)</?(p|div|br|li|tr|h[1-6]|section|article|header|footer|blockquote|pre)[^>]*>").unwrap();
    text = block_re.replace_all(&text, "\n").to_string();
    text = tag_re.replace_all(&text, " ").to_string();
    text = entity_re
        .replace_all(&text, |caps: &regex::Captures| match &caps[1] {
            "nbsp" => " ".to_string(),
            "amp" => "&".to_string(),
            "lt" => "<".to_string(),
            "gt" => ">".to_string(),
            "quot" => "\"".to_string(),
            _ => "'".to_string(),
        })
        .to_string();
    text = space_re.replace_all(&text, " ").to_string();
    text = newline_re.replace_all(&text, "\n\n").to_string();
    text.trim().to_string()
}

/// Sentence-aware chunking with overlap (chars, not bytes).
#[pyfunction]
#[pyo3(signature = (text, max_chars = 1800, overlap = 200))]
fn chunk_text(text: &str, max_chars: usize, overlap: usize) -> Vec<String> {
    let normalized: String = text.split_whitespace().collect::<Vec<_>>().join(" ");
    if normalized.is_empty() {
        return Vec::new();
    }
    let chars: Vec<char> = normalized.chars().collect();
    if chars.len() <= max_chars {
        return vec![normalized];
    }
    let mut chunks = Vec::new();
    let mut start = 0usize;
    while start < chars.len() {
        let mut end = (start + max_chars).min(chars.len());
        if end < chars.len() {
            let window = &chars[start..end];
            let mut boundary = None;
            for i in (0..window.len()).rev() {
                if matches!(window[i], '.' | '!' | '?' | '\n') && i > (max_chars * 55) / 100 {
                    boundary = Some(i + 1);
                    break;
                }
            }
            if let Some(b) = boundary {
                end = start + b;
            }
        }
        let chunk: String = chars[start..end].iter().collect();
        let chunk = chunk.trim().to_string();
        if !chunk.is_empty() {
            chunks.push(chunk);
        }
        if end >= chars.len() {
            break;
        }
        start = end.saturating_sub(overlap).max(start + 1);
    }
    chunks
}

#[pymodule]
fn outsearch_core(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(bm25_scores, m)?)?;
    m.add_function(wrap_pyfunction!(dedupe_indices, m)?)?;
    m.add_function(wrap_pyfunction!(clean_html, m)?)?;
    m.add_function(wrap_pyfunction!(chunk_text, m)?)?;
    Ok(())
}
