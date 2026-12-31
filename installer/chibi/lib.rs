//! What a voice says between the text and the sound is one line: every symbol with its pitch, "<bos>0 k1 o2 <eos>0".
use std::panic::{AssertUnwindSafe, catch_unwind};
use std::slice::from_raw_parts;

use chibi_tts::model::{Model, Options};
use chibi_yomi::words::Words;

pub struct Voices {
    speech: Model<'static>, // these two read from `files`, so they come first and go first
    reader: chibi_yomi::model::Model<'static>,
    words: Words,
    _files: [Vec<u32>; 2],
    line: String,
    sound: Vec<f32>,
}

/// A copy whose address is a multiple of 4, as the models need it.
fn aligned(file: &[u8]) -> Vec<u32> {
    file.chunks(4).map(|part| {
        let mut word = [0; 4];
        word[..part.len()].copy_from_slice(part);
        u32::from_ne_bytes(word)
    }).collect()
}

fn load(speech: &[u8], reader: &[u8], words: &[u8]) -> Result<Voices, String> {
    let files = [aligned(speech), aligned(reader)];
    // The memory of a Vec stays where it is when the Vec moves.
    let bytes = |at: usize, length| -> &'static [u8] { unsafe { from_raw_parts(files[at].as_ptr().cast(), length) } };
    Ok(Voices {
        speech: Model::new(&chibi_core::gguf::read(bytes(0, speech.len()))?)?,
        reader: chibi_yomi::model::Model::new(&chibi_core::gguf::read(bytes(1, reader.len()))?)?,
        words: Words::parse(std::str::from_utf8(words).map_err(|e| e.to_string())?)?,
        _files: files,
        line: String::new(),
        sound: Vec::new(),
    })
}

fn read(voices: &Voices, sentence: &str) -> Option<String> {
    let (text, spans) = voices.words.find(sentence, &Words::default());
    let found = voices.reader.read(&text, &spans).ok()?;
    let said = chibi_yomi::layer1::layer1(&text, &found.tokens, &found.long).ok()?;
    Some(said.symbols.iter().zip(&said.pitch).map(|(symbol, pitch)| format!("{symbol}{pitch}")).collect::<Vec<_>>().join(" "))
}

fn speak(voices: &Voices, line: &str, voice: &str, speed: f32) -> Option<Vec<f32>> {
    let config = &voices.speech.config;
    let id = |name: &str| config.symbols.iter().position(|symbol| symbol == name);
    let (mut ids, mut pitch) = (Vec::new(), Vec::new());
    for part in line.split(' ') {
        let (symbol, level) = part.split_at_checked(part.len().checked_sub(1)?)?;
        ids.push(id(symbol).or_else(|| id("<unk>"))?);
        pitch.push(level.parse().ok().filter(|level| *level < config.pitch_values)?);
    }
    let voice = config.voices.iter().position(|name| name == voice)?;
    let options = Options { voice, speed, pitch_shift: 0.0, pitch_range: 1.0, seed: 0 };
    voices.speech.synthesize::<String>(&ids, &pitch, &options, None, None, Ok).ok().map(|said| said.audio)
}

unsafe fn text<'a>(data: *const u8, length: usize) -> Option<&'a str> {
    std::str::from_utf8(unsafe { from_raw_parts(data, length) }).ok()
}

/// Null when one of the files is not what it should be. An error in here must never end Lingua, so each function that
/// calculates catches it.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn chibi_load(speech: *const u8, speech_length: usize, reader: *const u8, reader_length: usize,
                                    words: *const u8, words_length: usize) -> *mut Voices {
    std::panic::set_hook(Box::new(|_| {})); // its message could contain what is read aloud
    let (speech, reader, words) = unsafe {
        (from_raw_parts(speech, speech_length), from_raw_parts(reader, reader_length), from_raw_parts(words, words_length))
    };
    match catch_unwind(|| load(speech, reader, words)) {
        Ok(Ok(voices)) => Box::into_raw(Box::new(voices)),
        _ => std::ptr::null_mut(),
    }
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn chibi_free(voices: *mut Voices) {
    drop(unsafe { Box::from_raw(voices) });
}

/// The length of the line, which stays at `line` until the next call. 0 when there is nothing to say, or too much.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn chibi_read(voices: &mut Voices, sentence: *const u8, length: usize, line: &mut *const u8) -> usize {
    let found = catch_unwind(AssertUnwindSafe(|| read(voices, unsafe { text(sentence, length) }?)));
    voices.line = found.ok().flatten().unwrap_or_default();
    *line = voices.line.as_ptr();
    voices.line.len()
}

/// The number of samples, which stay at `sound` until the next call. 0 when the line cannot be said.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn chibi_speak(voices: &mut Voices, line: *const u8, length: usize, voice: *const u8,
                                     voice_length: usize, speed: f32, sound: &mut *const f32) -> usize {
    let said = catch_unwind(AssertUnwindSafe(|| {
        speak(voices, unsafe { text(line, length) }?, unsafe { text(voice, voice_length) }?, speed)
    }));
    voices.sound = said.ok().flatten().unwrap_or_default();
    *sound = voices.sound.as_ptr();
    voices.sound.len()
}
