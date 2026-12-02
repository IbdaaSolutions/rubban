//! The app icon: the board's own mark (`board/public/icon.svg`) redrawn, so the app and the board
//! look the same — a ring around an upright diamond on a dark rounded square. The menu-bar variant
//! is the ring and diamond alone; a filled diamond means the server is running, a hollow one that
//! it is stopped, so the state is never shown by colour alone.

// The board icon's colours, on its 64-unit geometry.
const BACKGROUND: [u8; 4] = [0x0E, 0x1A, 0x24, 255];
const DIAMOND: [u8; 4] = [0x5C, 0xC3, 0xBE, 255];
const RING: [u8; 4] = [0xE6, 0xEE, 0xF2, 255];
const SUPERSAMPLE: u32 = 4; // samples per pixel side, for smooth edges

/// RGBA pixels, `size`×`size`. `template`: black on transparent, for the macOS menu bar (it tints
/// it itself). `inset`: the share of each side left empty.
pub fn draw(size: u32, running: bool, template: bool, inset: f64) -> Vec<u8> {
    let n = SUPERSAMPLE;
    let mut out = vec![0u8; (size * size * 4) as usize];
    let scale = (1.0 - 2.0 * inset) / 64.0 * size as f64; // pixels per unit
    let pad = size as f64 * inset;
    let ink = if template { [0, 0, 0, 255] } else { RING };
    let ring_w = if template { 4.0 } else { 3.0 }; // a little heavier where it is small
    for py in 0..size {
        for px in 0..size {
            let mut acc = [0f64; 4]; // premultiplied
            for sy in 0..n {
                for sx in 0..n {
                    let x = ((px as f64 + (sx as f64 + 0.5) / n as f64) - pad) / scale;
                    let y = ((py as f64 + (sy as f64 + 0.5) / n as f64) - pad) / scale;
                    let mut c = [0f64; 4];
                    let mut over = |rgba: [u8; 4]| {
                        let a = rgba[3] as f64 / 255.0;
                        for i in 0..3 {
                            c[i] = rgba[i] as f64 / 255.0 * a + c[i] * (1.0 - a);
                        }
                        c[3] = a + c[3] * (1.0 - a);
                    };
                    if !template && rounded_rect(x, y, 64.0, 14.0) {
                        over(BACKGROUND);
                    }
                    let r = ((x - 32.0).powi(2) + (y - 32.0).powi(2)).sqrt();
                    if (22.0 - ring_w..=22.0).contains(&r) {
                        over(ink);
                    }
                    let d = (x - 32.0).abs() / 8.0 + (y - 32.0).abs() / 24.0; // 1 on the edge
                    if template && !running {
                        // the outline, 3 units wide across the edge (distance via the gradient)
                        let grad = (1.0f64 / 64.0 + 1.0 / 576.0).sqrt();
                        if ((d - 1.0) / grad).abs() <= 1.5 {
                            over(ink);
                        }
                    } else if d <= 1.0 {
                        over(if template { ink } else { DIAMOND });
                    }
                    for i in 0..4 {
                        acc[i] += c[i];
                    }
                }
            }
            let k = (n * n) as f64;
            let a = acc[3] / k;
            let o = ((py * size + px) * 4) as usize;
            for i in 0..3 {
                out[o + i] = if a > 0.0 { (acc[i] / k / a * 255.0).round() as u8 } else { 0 };
            }
            out[o + 3] = (a * 255.0).round() as u8;
        }
    }
    out
}

fn rounded_rect(x: f64, y: f64, side: f64, radius: f64) -> bool {
    if !(0.0..=side).contains(&x) || !(0.0..=side).contains(&y) {
        return false;
    }
    let cx = x.clamp(radius, side - radius);
    let cy = y.clamp(radius, side - radius);
    (x - cx).powi(2) + (y - cy).powi(2) <= radius * radius
}
