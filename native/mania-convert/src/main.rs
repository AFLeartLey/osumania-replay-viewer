use rosu_pp::{
    Beatmap, GameMods,
    model::{hit_object::HitObjectKind, mode::GameMode},
};
use std::io::{self, Read};
fn main() -> Result<(), Box<dyn std::error::Error>> {
    let mut bytes = Vec::new();
    io::stdin().read_to_end(&mut bytes)?;
    let mods = std::env::args()
        .nth(1)
        .unwrap_or_default()
        .parse::<u32>()
        .unwrap_or_default();
    let b = Beatmap::from_bytes(&bytes)?.convert(GameMode::Mania, &GameMods::from(mods))?;
    println!("{}", b.cs);
    for o in b.hit_objects {
        let col = (o.pos.x * b.cs / 512.0).floor().clamp(0.0, b.cs - 1.0);
        match o.kind {
            HitObjectKind::Circle => println!("{} {} -1", col, o.start_time),
            HitObjectKind::Hold(h) => {
                println!("{} {} {}", col, o.start_time, o.start_time + h.duration)
            }
            _ => return Err("unexpected object".into()),
        }
    }
    Ok(())
}
