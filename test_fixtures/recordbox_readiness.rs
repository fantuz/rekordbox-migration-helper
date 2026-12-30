// Offline driver for test_usb_deck_fixture.py. The included modules come from
// a hash-checked Recordbox checkout and are staged only in a temporary folder.
#![allow(dead_code)]
use std::path::Path;

// Only the two error operations used by the pinned code. Preserve std::io
// errors so the production missing-file classification still sees their kind.
macro_rules! bail {
    ($($arg:tt)*) => { return Err(format!($($arg)*).into()) };
}
macro_rules! ensure {
    ($ok:expr, $($arg:tt)*) => {
        if !$ok {
            bail!($($arg)*);
        }
    };
}
mod anyhow {
    pub type Error = Box<dyn std::error::Error>;
    pub type Result<T> = std::result::Result<T, Error>;
    pub trait Context<T> {
        fn context(self, message: &'static str) -> Result<T>;
    }
    impl<T> Context<T> for Option<T> {
        fn context(self, message: &'static str) -> Result<T> {
            self.ok_or_else(|| message.into())
        }
    }
    impl<T, E> Context<T> for std::result::Result<T, E> {
        fn context(self, message: &'static str) -> Result<T> {
            self.map_err(|_| message.into())
        }
    }
}
mod anlz {
    include!("anlz.rs");
}
mod pdb {
    include!("pdb.rs");
}
mod usb_target {
    use crate::anyhow::{Context, Result};
    use std::{
        fs,
        path::{Component, Path, PathBuf},
    };
    include!("usb_target.rs");

    pub struct Catalogs {
        pub main: Option<PathBuf>,
    }
    impl Catalogs {
        pub fn inspect(root: &Path) -> Result<Self> {
            Ok(Self {
                main: Some(root.join("PIONEER/rekordbox/export.pdb")),
            })
        }
    }
}
mod usb {
    use crate::{anyhow::Result, pdb};
    use std::collections::BTreeMap;
    include!("usb.rs");

    // The fixture provides a decoded classic track, bypassing DeviceSQL.
    pub struct DevTrack {
        pub file_path: String,
        pub analyze_path: String,
    }
    pub struct Library {
        pub tracks: BTreeMap<u32, DevTrack>,
    }
    pub fn parse_pdb(data: Vec<u8>) -> Result<Library> {
        let row = std::str::from_utf8(&data)?;
        let (file, analysis) = row.split_once('\t').ok_or("expected one synthetic row")?;
        let track = DevTrack {
            file_path: file.into(),
            analyze_path: analysis.into(),
        };
        Ok(Library {
            tracks: [(1, track)].into(),
        })
    }
    pub fn path_key(path: &str) -> String {
        assert!(
            path.is_ascii(),
            "fixture does not implement Unicode normalization"
        );
        path.to_ascii_lowercase()
    }
}
mod onelibrary {
    use crate::anyhow::Result;
    use std::path::Path;
    pub struct UsbPayload {
        pub tracks: Vec<UsbTrack>,
        pub orphan_cues: usize,
    }
    pub struct UsbTrack {
        pub path: String,
        pub cues: usize,
        pub unknown_cues: usize,
    }
    // Feed the same optional-reader outcomes as the synthetic doctor reports.
    pub fn usb_payload_if_configured(_: &Path) -> Result<Option<UsbPayload>> {
        match std::env::args().nth(5).unwrap().as_str() {
            "unconfigured" => Ok(None),
            "unreadable" => Err("synthetic reader failure".into()),
            "readable" => Ok(Some(UsbPayload {
                tracks: vec![UsbTrack {
                    path: "/Contents/fixture.wav".into(),
                    cues: 0,
                    unknown_cues: 0,
                }],
                orphan_cues: 0,
            })),
            _ => panic!("reader should not have been called"),
        }
    }
}
mod readiness {
    include!("usb_readiness.rs");

    // Print actual fields, including the two independent cue scopes. Expected
    // statuses and model lists exist only in the shared fixture and Python test.
    pub fn run(root: &Path, classic: bool, inspected: bool, one: bool, reader: bool) {
        let audio = inspected.then_some(ClassicAudio {
            tracks: 1,
            reported_issues: 0,
            readable_nonempty: Some(1),
        });
        let report = Readiness::check(root, classic, one, audio, reader);
        let deck = report.deck_compatibility;
        for row in [deck.classic, deck.one_library] {
            println!("{:?}\t{}", row.status, row.models.join("\t"));
        }
        println!("{}", deck.hardware_playback_verified);
        let files = report.file_evidence;
        for cues in [files.cue_sidecars, files.one_library_cues] {
            if let Some(cues) = cues {
                println!(
                    "{} {} {} {} {}",
                    cues.present, cues.none, cues.unknown, cues.missing_analysis, cues.not_checked
                );
            } else {
                println!("unchecked");
            }
        }
    }
}
fn main() {
    let args: Vec<_> = std::env::args().collect();
    assert_eq!(args.len(), 6);
    readiness::run(
        Path::new(&args[1]),
        args[2] == "1",
        args[3] == "1",
        args[4] == "1",
        args[5] != "off",
    );
}
