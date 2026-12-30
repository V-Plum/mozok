//! Слово-активатор (AH-196): маленька модель розпізнає задану фразу просто на цьому комп'ютері.
//! Доки фраза не прозвучала, звук нікуди не йде й ніде не зберігається.
//!
//! Модель англомовна й складає слова з власних шматків (`tokens.txt`). Тому фразу іншою мовою спершу
//! пишемо латинкою, а далі додаємо варіанти написання, якими модель «чує» незнайомі слова:
//! на перевірці синтезованими голосами «MOZOK» вона вгадала 2 рази з 22, а «MOSOK» — 17.

use std::collections::HashSet;
use std::path::Path;

use sherpa_onnx::{KeywordSpotter, KeywordSpotterConfig, OnlineStream};

/// Чутливість 1…5 → (надбавка шляху фрази, поріг упевненості). Підібрано на 22 фразах «за» й 15 «проти».
const LEVELS: [(f32, f32); 5] = [(1.0, 0.25), (1.5, 0.15), (2.0, 0.10), (4.0, 0.02), (6.0, 0.01)];
const MAX_VARIANTS: usize = 8;

pub struct Detector {
    spotter: KeywordSpotter,
    stream: OnlineStream,
}

/// Чи лежить модель там, де її кладе інсталятор.
pub fn available(dir: &Path) -> bool {
    ["encoder.onnx", "decoder.onnx", "joiner.onnx", "tokens.txt"].iter().all(|f| dir.join(f).is_file())
}

/// Чи можна скласти фразу зі шматків моделі; помилка — як у `keywords`.
pub fn check(dir: &Path, phrase: &str) -> Result<(), String> {
    let tokens = std::fs::read_to_string(dir.join("tokens.txt")).map_err(|e| e.to_string())?;
    let vocab: HashSet<&str> = tokens.lines().filter_map(|l| l.split_whitespace().next()).collect();
    keywords(phrase, &vocab, 3).map(|_| ())
}

impl Detector {
    pub fn new(dir: &Path, phrase: &str, sensitivity: u8) -> Result<Detector, String> {
        let tokens = std::fs::read_to_string(dir.join("tokens.txt")).map_err(|e| e.to_string())?;
        let vocab: HashSet<&str> = tokens.lines().filter_map(|l| l.split_whitespace().next()).collect();
        let keywords = keywords(phrase, &vocab, sensitivity)?;
        let path = |name: &str| Some(dir.join(name).to_string_lossy().into_owned());
        let mut config = KeywordSpotterConfig::default();
        config.model_config.transducer.encoder = path("encoder.onnx");
        config.model_config.transducer.decoder = path("decoder.onnx");
        config.model_config.transducer.joiner = path("joiner.onnx");
        config.model_config.tokens = path("tokens.txt");
        config.model_config.num_threads = 1;
        config.keywords_buf = Some(keywords);
        let spotter = KeywordSpotter::create(&config).ok_or("model")?;
        let stream = spotter.create_stream();
        Ok(Detector { spotter, stream })
    }

    /// Нова порція звуку (16 кГц, моно). `true` — фраза прозвучала.
    pub fn feed(&mut self, samples: &[f32]) -> bool {
        self.stream.accept_waveform(16_000, samples);
        let mut heard = false;
        while self.spotter.is_ready(&self.stream) {
            self.spotter.decode(&self.stream);
            if self.spotter.get_result(&self.stream).is_some_and(|r| !r.keyword.is_empty()) {
                self.spotter.reset(&self.stream);
                heard = true;
            }
        }
        heard
    }
}

/// Літери іншої абетки — латинкою, як їх почув би англомовний слухач.
fn latin(phrase: &str) -> String {
    let mut out = String::new();
    for c in phrase.to_lowercase().chars() {
        let s = match c {
            'а' => "a", 'б' => "b", 'в' => "v", 'г' => "h", 'ґ' => "g", 'д' => "d", 'е' => "e", 'є' => "ye", 'ж' => "zh",
            'з' => "z", 'и' => "y", 'і' => "i", 'ї' => "yi", 'й' => "y", 'к' => "k", 'л' => "l", 'м' => "m", 'н' => "n",
            'о' => "o", 'п' => "p", 'р' => "r", 'с' => "s", 'т' => "t", 'у' => "u", 'ф' => "f", 'х' => "h", 'ц' => "ts",
            'ч' => "ch", 'ш' => "sh", 'щ' => "shch", 'ю' => "yu", 'я' => "ya", 'ь' | '\'' | '’' | 'ʼ' => "",
            'a'..='z' => { out.push(c); continue }
            _ => " ",
        };
        out.push_str(s);
    }
    out.split_whitespace().collect::<Vec<_>>().join(" ").to_uppercase()
}

/// Слово шматками моделі: щоразу найдовший, що є у словнику. `None` — літери, якої модель не знає.
fn pieces(word: &str, vocab: &HashSet<&str>) -> Option<Vec<String>> {
    let chars: Vec<char> = word.chars().collect();
    let (mut at, mut out) = (0, Vec::new());
    while at < chars.len() {
        let mut found = None;
        for end in (at + 1..=chars.len()).rev() {
            let piece: String = chars[at..end].iter().collect();
            let piece = if at == 0 { format!("▁{piece}") } else { piece };
            if vocab.contains(piece.as_str()) {
                found = Some((piece, end));
                break;
            }
        }
        // Першої літери слова окремим шматком може не бути: тоді «▁» і літера.
        let (piece, end) = match found {
            Some(hit) => hit,
            None if at == 0 && vocab.contains("▁") && vocab.contains(chars[0].to_string().as_str()) => {
                out.push("▁".to_string());
                (chars[0].to_string(), 1)
            }
            None => return None,
        };
        out.push(piece);
        at = end;
    }
    Some(out)
}

/// Як ще модель може почути останнє слово: дзвінке як глухе, інше закінчення.
fn variants(last: &str) -> Vec<String> {
    let mut out = vec![last.to_string()];
    let mut add = |w: String| {
        if w.chars().count() >= 3 && !out.contains(&w) {
            out.push(w);
        }
    };
    let soft = last.replace('Z', "S");
    add(soft.clone());
    for base in [soft.as_str(), last] {
        let chars: Vec<char> = base.chars().collect();
        let n = chars.len();
        if n < 4 {
            continue;
        }
        let head: String = chars[..n - 1].iter().collect();
        if chars[n - 1] == 'K' {
            add(format!("{head}C"));
        }
        if !"AEIOUY".contains(chars[n - 1]) {
            if chars[n - 2] == 'O' {
                let stem: String = chars[..n - 2].iter().collect();
                add(format!("{stem}A{}", chars[n - 1]));
            }
            add(head);
        }
    }
    out.truncate(MAX_VARIANTS);
    out
}

/// Рядки для моделі: «шматки :надбавка #поріг @назва», по одному на варіант написання.
pub fn keywords(phrase: &str, vocab: &HashSet<&str>, sensitivity: u8) -> Result<String, String> {
    let text = latin(phrase);
    let words: Vec<&str> = text.split(' ').filter(|w| !w.is_empty()).collect();
    let letters: usize = words.iter().map(|w| w.len()).sum();
    if words.is_empty() || letters < 4 {
        return Err("short".into());
    }
    let (score, threshold) = LEVELS[(sensitivity.clamp(1, 5) - 1) as usize];
    let (last, head) = words.split_last().ok_or("short")?;
    let mut lines = Vec::new();
    for (i, form) in variants(last).iter().enumerate() {
        let mut row = Vec::new();
        for word in head.iter().copied().chain(std::iter::once(form.as_str())) {
            row.extend(pieces(word, vocab).ok_or("letters")?);
        }
        lines.push(format!("{} :{score} #{threshold} @v{i}", row.join(" ")));
    }
    Ok(lines.join("\n"))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn dir() -> std::path::PathBuf {
        Path::new(env!("CARGO_MANIFEST_DIR")).join("resources").join("kws")
    }

    #[test]
    fn spelling() {
        assert_eq!(latin("Гей, Мозок!"), "HEY MOZOK");
        assert_eq!(latin("  hey   Mozok "), "HEY MOZOK");
        assert_eq!(latin("Джарвіс"), "DZHARVIS");
        assert_eq!(variants("MOZOK"), ["MOZOK", "MOSOK", "MOSOC", "MOSAK", "MOSO", "MOZOC", "MOZAK", "MOZO"]);
    }

    #[test]
    fn keyword_lines() {
        let tokens = std::fs::read_to_string(dir().join("tokens.txt")).unwrap();
        let vocab: HashSet<&str> = tokens.lines().filter_map(|l| l.split_whitespace().next()).collect();
        let k = keywords("Hey Mozok", &vocab, 3).unwrap();
        assert!(k.lines().next().unwrap().starts_with("▁HE Y ▁MO Z O K :2 #0.1 @v0"), "{k}");
        assert!(k.contains("▁HE Y ▁MO S O K :2"), "{k}");
        assert_eq!(keywords("Гей Мозок", &vocab, 3).unwrap(), k);
        assert!(keywords("Джарвіс", &vocab, 1).unwrap().contains(":1 #0.25"));
        assert_eq!(keywords("ой", &vocab, 3), Err("short".into()));
        assert_eq!(keywords("привіт 123", &vocab, 3).map(|_| ()), Ok(()));
    }

    /// Синтезовані фрази (16 кГц WAV): MOZOK_TEST_KWS=тека з p_*.wav («за») і n_*.wav («проти»).
    #[test]
    fn hears_the_phrase() {
        let Ok(folder) = std::env::var("MOZOK_TEST_KWS") else { return };
        let (mut hit, mut all, mut wrong) = (0, 0, Vec::new());
        for entry in std::fs::read_dir(folder).unwrap().flatten() {
            let name = entry.file_name().to_string_lossy().into_owned();
            if !name.ends_with(".wav") || !(name.starts_with("p_") || name.starts_with("n_")) {
                continue;
            }
            let raw = std::fs::read(entry.path()).unwrap();
            let mut pcm: Vec<f32> = raw[44..].chunks_exact(2).map(|b| i16::from_le_bytes([b[0], b[1]]) as f32 / 32768.0).collect();
            pcm.extend(std::iter::repeat(0.0).take(8000));
            let mut detector = Detector::new(&dir(), "Hey Mozok", 3).unwrap();
            let heard = pcm.chunks(640).fold(false, |seen, chunk| detector.feed(chunk) || seen);
            if name.starts_with("p_") {
                all += 1;
                hit += heard as usize;
            } else if heard {
                wrong.push(name);
            }
        }
        assert!(wrong.is_empty(), "хибні спрацювання: {wrong:?}");
        assert!(all > 0 && hit * 4 >= all * 3, "почуто {hit} з {all}");
    }
}
