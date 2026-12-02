# Third-party notices

Rubban itself is under the Apache License 2.0 ([LICENSE](LICENSE), [NOTICE](NOTICE)). The built
board and the desktop apps also contain the work below. Every package and its licence is listed
in [docs/dependencies.md](docs/dependencies.md); this file holds the notices those licences ask
to travel with the software.

## Fonts in the built board

**IBM Plex Sans** and **IBM Plex Sans Arabic** (npm: `@fontsource/ibm-plex-sans`,
`@fontsource/ibm-plex-sans-arabic`). Copyright 2019 IBM Corp. All rights reserved. Licensed
under the SIL Open Font License, Version 1.1, reproduced at the end of this file.

**Symbols Nerd Font Mono, a subset**
(`board/src/app/terminal/fonts/symbols-nerd-font-mono-subset.woff2`), from Nerd Fonts 3.5.1,
https://github.com/ryanoasis/nerd-fonts. Copyright (c) 2014 Ryan L McIntyre. MIT; the licence
file from the release is [board/src/app/terminal/fonts/LICENSE](board/src/app/terminal/fonts/LICENSE).
The glyphs keep the licences of their sources, listed by code point in
[board/src/app/terminal/fonts/NOTICE.md](board/src/app/terminal/fonts/NOTICE.md):

- Font Awesome Free icons, by Fonticons, Inc., https://fontawesome.com. Licensed under
  CC BY 4.0, https://creativecommons.org/licenses/by/4.0/. The glyphs were subset and had their
  hinting removed.
- Material Design Icons, https://github.com/Templarian/MaterialDesign. Licensed under the
  Apache License 2.0, the same text as [LICENSE](LICENSE).
- Powerline Extra Symbols, IEC Power Symbols, Octicons, Seti-UI and Devicons: MIT. Powerline
  Symbols: free to use, in upstream's words.

## In the desktop apps

**CPython**, a standalone build from python-build-standalone,
https://github.com/astral-sh/python-build-standalone. Python Software Foundation License
Version 2. The licence texts of Python and of the libraries built into it ship inside the app,
in the bundled Python's own licence files.

**pystray** (LGPL-3.0) and **python-xlib** (LGPL-2.0-or-later, Linux only). Both ship unmodified
as ordinary Python files in the app's `site-packages`, so you can replace either with your own
version. Sources: https://github.com/moses-palmer/pystray and
https://github.com/python-xlib/python-xlib.

The other Python and npm packages in the apps and the board are under MIT, BSD, ISC, Apache-2.0
or MPL-2.0 terms; each package carries its own licence file where it is installed.

## In the Rust port's app

The app in `rust/` is one compiled program built from the Rust crates in
[rust/Cargo.lock](rust/Cargo.lock), summarised in [docs/dependencies.md](docs/dependencies.md).
All are under MIT, Apache-2.0, BSD, ISC, Zlib or Unicode-3.0 terms, with two exceptions:
**option-ext** (MPL-2.0, unmodified; source at https://crates.io/crates/option-ext) and
**webpki-roots** (CDLA-Permissive-2.0: Mozilla's root certificate list, as data).

The app carries their licence texts with it: `Contents/Resources/THIRD-PARTY-LICENSES.txt`
inside the bundle lists every crate with its version, its licence and the licence files from the
crate's own package (written at build time by `rust/scripts/third-party-licenses.py`). A few
crates publish no licence file in their package; those are listed with their licence and where
their source is. This file, [LICENSE](LICENSE) and [NOTICE](NOTICE) are in the same folder.

## SIL Open Font License, Version 1.1

This Font Software is licensed under the SIL Open Font License, Version 1.1.
This license is copied below, and is also available with a FAQ at:
http://scripts.sil.org/OFL


-----------------------------------------------------------
SIL OPEN FONT LICENSE Version 1.1 - 26 February 2007
-----------------------------------------------------------

PREAMBLE
The goals of the Open Font License (OFL) are to stimulate worldwide
development of collaborative font projects, to support the font creation
efforts of academic and linguistic communities, and to provide a free and
open framework in which fonts may be shared and improved in partnership
with others.

The OFL allows the licensed fonts to be used, studied, modified and
redistributed freely as long as they are not sold by themselves. The
fonts, including any derivative works, can be bundled, embedded,
redistributed and/or sold with any software provided that any reserved
names are not used by derivative works. The fonts and derivatives,
however, cannot be released under any other type of license. The
requirement for fonts to remain under this license does not apply
to any document created using the fonts or their derivatives.

DEFINITIONS
"Font Software" refers to the set of files released by the Copyright
Holder(s) under this license and clearly marked as such. This may
include source files, build scripts and documentation.

"Reserved Font Name" refers to any names specified as such after the
copyright statement(s).

"Original Version" refers to the collection of Font Software components as
distributed by the Copyright Holder(s).

"Modified Version" refers to any derivative made by adding to, deleting,
or substituting -- in part or in whole -- any of the components of the
Original Version, by changing formats or by porting the Font Software to a
new environment.

"Author" refers to any designer, engineer, programmer, technical
writer or other person who contributed to the Font Software.

PERMISSION & CONDITIONS
Permission is hereby granted, free of charge, to any person obtaining
a copy of the Font Software, to use, study, copy, merge, embed, modify,
redistribute, and sell modified and unmodified copies of the Font
Software, subject to the following conditions:

1) Neither the Font Software nor any of its individual components,
in Original or Modified Versions, may be sold by itself.

2) Original or Modified Versions of the Font Software may be bundled,
redistributed and/or sold with any software, provided that each copy
contains the above copyright notice and this license. These can be
included either as stand-alone text files, human-readable headers or
in the appropriate machine-readable metadata fields within text or
binary files as long as those fields can be easily viewed by the user.

3) No Modified Version of the Font Software may use the Reserved Font
Name(s) unless explicit written permission is granted by the corresponding
Copyright Holder. This restriction only applies to the primary font name as
presented to the users.

4) The name(s) of the Copyright Holder(s) or the Author(s) of the Font
Software shall not be used to promote, endorse or advertise any
Modified Version, except to acknowledge the contribution(s) of the
Copyright Holder(s) and the Author(s) or with their explicit written
permission.

5) The Font Software, modified or unmodified, in part or in whole,
must be distributed entirely under this license, and must not be
distributed under any other license. The requirement for fonts to
remain under this license does not apply to any document created
using the Font Software.

TERMINATION
This license becomes null and void if any of the above conditions are
not met.

DISCLAIMER
THE FONT SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND,
EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO ANY WARRANTIES OF
MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT
OF COPYRIGHT, PATENT, TRADEMARK, OR OTHER RIGHT. IN NO EVENT SHALL THE
COPYRIGHT HOLDER BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY,
INCLUDING ANY GENERAL, SPECIAL, INDIRECT, INCIDENTAL, OR CONSEQUENTIAL
DAMAGES, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING
FROM, OUT OF THE USE OR INABILITY TO USE THE FONT SOFTWARE OR FROM
OTHER DEALINGS IN THE FONT SOFTWARE.
