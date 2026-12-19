# extensions/rtfm/rust/knowledge/__init__.py

from __future__ import annotations

from dataclasses import dataclass

from .extra import (
    COMPLEXITY_DB,
    EDITIONS_DB,
    GOTCHAS_DB,
    IDIOMS_DB,
    PRIMITIVE_TYPES,
    SYNTAX_DB,
    ComplexityInfo,
    EditionInfo,
    GotchaInfo,
    IdiomInfo,
    SyntaxInfo,
    all_keywords,
    keyword_kind,
)
from .references import COLLECTION_COMPLEXITY, EDITION_SUMMARIES, GOTCHAS, IDIOMS, SYNTAX, RustReference, RustTip


@dataclass(frozen=True, slots=True)
class RustConcept:
    key: str
    title: str
    summary: str
    example: str
    doc_url: str
    aliases: tuple[str, ...] = ()


KNOWLEDGE: tuple[RustConcept, ...] = (
    RustConcept(
        "variables-mutability",
        "Variables, mutability, and shadowing",
        (
            "Bindings are immutable by default; add `mut` to allow reassignment or in-place mutation. "
            "`let` shadowing creates a brand-new binding with the same name (even with a different type) "
            "without needing `mut`. `const` values are inlined at compile time and require explicit types, "
            "while `static` items occupy a fixed memory address for the entire program (`'static`)."
        ),
        (
            "const MAX_RETRIES: u32 = 3;\n"
            'let count = "42";\n'
            "let count: usize = count.parse().unwrap(); // shadowed with new type\n"
            "let mut total = count;\n"
            "total += 1;"
        ),
        "https://doc.rust-lang.org/book/ch03-01-variables-and-mutability.html",
        ("mut", "immutability", "shadowing", "const", "static", "let"),
    ),
    RustConcept(
        "data-types",
        "Scalar and compound data types",
        (
            "Rust is statically typed with signed/unsigned integers (`i8`..`i128`, `isize`/`usize`), "
            "IEEE-754 floats (`f32`, `f64`), `bool`, and 4-byte Unicode scalar `char`. Integer overflow "
            "panics in debug builds and wraps in release builds unless you use explicit `checked_*`, "
            "`saturating_*`, or `wrapping_*` methods. Compound types include fixed-length heterogeneous "
            "tuples, stack-allocated fixed-size arrays `[T; N]`, the unit type `()`, and the never type `!`."
        ),
        (
            "let pair: (u8, char) = (255, '🦀');\n"
            "let safe_sum: Option<u8> = pair.0.checked_add(1); // None instead of overflow\n"
            "let zeros: [i32; 4] = [0; 4];"
        ),
        "https://doc.rust-lang.org/book/ch03-02-data-types.html",
        (
            "primitives",
            "integers",
            "overflow",
            "tuples",
            "arrays",
            "unit type",
            "never type",
        ),
    ),
    RustConcept(
        "control-flow",
        "Expressions and control flow",
        (
            "Almost everything in Rust—including `if`, `match`, `loop`, and `{ ... }` blocks—is an "
            "expression that evaluates to a value. `loop` can return a value via `break value`, and "
            "nested loops can be targeted with `'label: loop`. `if let`, `while let`, and `let ... else` "
            "handle single-pattern matching ergonomically without full `match` boilerplate."
        ),
        (
            "fn parse_port(raw: Option<&str>) -> u16 {\n"
            "    let Some(text) = raw else {\n"
            "        return 8080;\n"
            "    };\n"
            "    text.parse().unwrap_or(8080)\n"
            "}"
        ),
        "https://doc.rust-lang.org/book/ch03-05-control-flow.html",
        (
            "if expression",
            "loop",
            "while let",
            "if let",
            "let else",
            "loop labels",
        ),
    ),
    RustConcept(
        "slices",
        "Slices (&[T] and &str)",
        (
            "A slice is a dynamically sized view into a contiguous sequence of elements owned elsewhere "
            "(such as a `Vec<T>`, array, or `String`). Because slices are unsized (`[T]`, `str`), they "
            "are always used behind a pointer like `&[T]` or `&mut [T]`, which is a two-word fat pointer "
            "storing a data address and a length. Prefer accepting `&[T]` or `&str` in function parameters "
            "instead of `&Vec<T>` or `&String`."
        ),
        (
            "fn first_two(items: &[i32]) -> &[i32] {\n"
            "    &items[..items.len().min(2)]\n"
            "}\n\n"
            "let nums = vec![10, 20, 30];\n"
            "assert_eq!(first_two(&nums), &[10, 20]);"
        ),
        "https://doc.rust-lang.org/book/ch04-03-slices.html",
        ("slice", "fat pointer", "array slice", "str slice", "subslice"),
    ),
    RustConcept(
        "strings",
        "Strings (String, &str, OsStr, Path)",
        (
            "`String` is an owned, growable, heap-allocated UTF-8 buffer, while `&str` is a borrowed "
            "UTF-8 string slice. Rust forbids direct byte indexing like `s[0]` because UTF-8 characters "
            "are 1-4 bytes wide; iterate explicitly with `.chars()` or `.bytes()`. For OS interfaces that "
            "may not be valid UTF-8, use `OsString`/`&OsStr`, `PathBuf`/`&Path`, or `CString`/`&CStr`."
        ),
        (
            'let owned = String::from("नमस्ते");\n'
            "let borrowed: &str = &owned;\n"
            "let char_count = borrowed.chars().count();\n"
            "let byte_len = borrowed.len();"
        ),
        "https://doc.rust-lang.org/book/ch08-02-strings.html",
        ("string", "str", "utf-8", "chars", "osstring", "pathbuf"),
    ),
    RustConcept(
        "structs",
        "Structs and record types",
        (
            "Structs group related data into named-field structs, tuple structs (`struct Point(f64, f64)`), "
            "or unit-like structs (`struct Marker;`) that occupy zero bytes. Struct update syntax (`..other`) "
            "fills remaining fields from another instance, moving any non-`Copy` fields that are transferred. "
            "Field visibility is private by default outside the defining module."
        ),
        (
            "struct Config {\n"
            "    host: String,\n"
            "    port: u16,\n"
            "}\n\n"
            'let base = Config { host: "localhost".into(), port: 8080 };\n'
            "let prod = Config { port: 443, ..base }; // moves `base.host`"
        ),
        "https://doc.rust-lang.org/book/ch05-01-defining-structs.html",
        ("struct", "tuple struct", "unit struct", "struct update syntax"),
    ),
    RustConcept(
        "methods",
        "Methods and associated functions",
        (
            "An `impl` block attaches methods and associated functions to a type. Methods take `&self` "
            "(shared borrow), `&mut self` (exclusive mutable borrow), or `self` (consumes ownership, "
            "useful for builders and type conversions). Associated functions without `self` (like `new`) "
            "are called with `Type::func()`. Rust applies automatic referencing/dereferencing when calling "
            "methods with dot syntax."
        ),
        (
            "struct Counter { value: u32 }\n\n"
            "impl Counter {\n"
            "    fn new() -> Self { Self { value: 0 } }\n"
            "    fn inc(&mut self) { self.value += 1; }\n"
            "    fn into_inner(self) -> u32 { self.value }\n"
            "}"
        ),
        "https://doc.rust-lang.org/book/ch05-03-method-syntax.html",
        ("impl", "self", "associated functions", "autoref", "builder"),
    ),
    RustConcept(
        "ownership",
        "Ownership and move semantics",
        (
            "Every value in Rust has a single owner, and when that owner goes out of scope the value is "
            "deterministically dropped (RAII). Assigning or passing a non-`Copy` value transfers ownership "
            "(a move), invalidating the previous binding at compile time to prevent double-frees and "
            "use-after-free bugs without a garbage collector."
        ),
        ('let first = String::from("hello");\nlet second = first; // ownership moves to `second`; `first` is now invalid\nprintln!("{second}");'),
        "https://doc.rust-lang.org/book/ch04-01-what-is-ownership.html",
        ("move", "move semantics", "raii", "memory management", "double free"),
    ),
    RustConcept(
        "borrowing",
        "References, borrowing, and NLL",
        (
            "A reference lets code access a value without taking ownership. Rust enforces Aliasing XOR "
            "Mutability: at any point, you may have either any number of shared references (`&T`) or one "
            "exclusive mutable reference (`&mut T`), never both. Non-lexical lifetimes (NLL) end a borrow "
            "at its last use rather than the end of the enclosing block, and reborrowing allows passing "
            "`&mut T` to helpers without permanently consuming the reference."
        ),
        (
            "let mut data = vec![1, 2, 3];\n"
            "let first = &data[0];\n"
            'println!("{first}"); // last use of shared borrow\n'
            "data.push(4);       // mutable borrow is now allowed (NLL)"
        ),
        "https://doc.rust-lang.org/book/ch04-02-references-and-borrowing.html",
        (
            "references",
            "mutable borrow",
            "immutable borrow",
            "nll",
            "aliasing xor mutability",
            "borrow checker",
        ),
    ),
    RustConcept(
        "copy-and-clone",
        "Copy vs Clone",
        (
            "`Copy` is a marker trait for types that can be duplicated with a trivial bitwise `memcpy` "
            "(like integers, `bool`, `char`, and `&T`), so assignment copies instead of moving. A type can "
            "only implement `Copy` if all its fields are `Copy` and it does not implement `Drop`. `Clone` "
            "is explicit (`.clone()`) and may perform arbitrary work such as heap allocation."
        ),
        (
            "#[derive(Copy, Clone, Debug)]\n"
            "struct Point { x: i32, y: i32 }\n\n"
            "let a = Point { x: 1, y: 2 };\n"
            "let b = a; // copied, `a` is still valid\n"
            'let s = String::from("hi").clone(); // explicit heap clone'
        ),
        "https://doc.rust-lang.org/std/marker/trait.Copy.html",
        ("copy", "clone", "memcpy", "bitwise copy", "marker trait"),
    ),
    RustConcept(
        "drop-and-raii",
        "Drop trait and deterministic destruction",
        (
            "Implementing `Drop` runs cleanup logic automatically when a value leaves scope—closing files, "
            "releasing mutex locks, or freeing heap memory. Local variables drop in reverse declaration "
            "order, while struct fields drop in declaration order. You cannot call `x.drop()` directly; "
            "use `std::mem::drop(x)` to release a resource early."
        ),
        (
            "struct Guard(&'static str);\n"
            "impl Drop for Guard {\n"
            '    fn drop(&mut self) { println!("releasing {}", self.0); }\n'
            "}\n\n"
            'let g = Guard("lock");\n'
            "drop(g); // runs `Drop::drop` immediately"
        ),
        "https://doc.rust-lang.org/book/ch15-03-drop.html",
        ("drop", "destructor", "raii", "mem::drop", "cleanup"),
    ),
    RustConcept(
        "lifetimes",
        "Lifetimes and elision rules",
        (
            "Lifetime parameters (`'a`) relate the scopes of input and output references so the compiler "
            "can prove no reference outlives its referent; they never extend how long a value lives. "
            "Elision rules omit annotations when unambiguous (each input ref gets its own lifetime; one "
            "input ref or `&self` propagates to the output). `'static` means a reference can live for the "
            "entire program or a type owns all its data with no non-`'static` borrows."
        ),
        (
            "struct Excerpt<'a> {\n"
            "    part: &'a str,\n"
            "}\n\n"
            "fn longer<'a>(left: &'a str, right: &'a str) -> &'a str {\n"
            "    if left.len() > right.len() { left } else { right }\n"
            "}"
        ),
        "https://doc.rust-lang.org/book/ch10-03-lifetime-syntax.html",
        (
            "lifetime elision",
            "dangling reference",
            "static lifetime",
            "borrow scope",
        ),
    ),
    RustConcept(
        "phantom-data",
        "PhantomData and variance",
        (
            "`PhantomData<T>` is a zero-sized marker used when a struct has an unused type or lifetime "
            "parameter. Beyond satisfying the compiler, it tells Rust about ownership, drop-check, "
            "`Send`/`Sync` auto-traits, and variance (covariant, contravariant, or invariant) over `T`—"
            "which is critical when wrapping raw pointers or FFI handles."
        ),
        (
            "use std::marker::PhantomData;\n\n"
            "struct Id<Tag> {\n"
            "    raw: u64,\n"
            "    _tag: PhantomData<Tag>,\n"
            "}\n"
            "struct User;\n"
            "let user_id: Id<User> = Id { raw: 7, _tag: PhantomData };"
        ),
        "https://doc.rust-lang.org/nomicon/phantom-data.html",
        (
            "phantomdata",
            "variance",
            "covariance",
            "invariance",
            "drop check",
            "type tag",
        ),
    ),
    RustConcept(
        "enums",
        "Enums and algebraic sum types",
        (
            "A Rust `enum` is a tagged union (sum type) where each variant can carry different data—"
            "unit, tuple, or named-struct fields. The compiler applies niche optimizations (for example, "
            "`Option<&T>` has the same size as `&T` using null as `None`), and `match` enforces "
            "exhaustiveness so adding a variant flags every unhandled site at compile time."
        ),
        (
            "enum Event {\n"
            "    Connected,\n"
            "    Message { user: String, body: String },\n"
            "    Error(u16),\n"
            "}\n\n"
            "fn handle(ev: Event) {\n"
            "    match ev {\n"
            '        Event::Connected => println!("ok"),\n'
            '        Event::Message { user, body } => println!("{user}: {body}"),\n'
            '        Event::Error(code) => eprintln!("err {code}"),\n'
            "    }\n"
            "}"
        ),
        "https://doc.rust-lang.org/book/ch06-00-enums.html",
        (
            "enum",
            "sum types",
            "tagged union",
            "exhaustiveness",
            "niche optimization",
        ),
    ),
    RustConcept(
        "option",
        "Option<T> and null safety",
        (
            "Rust has no `null` value; absence is encoded explicitly with `Option<T>` (`Some(T)` or "
            "`None`). Rich combinators like `map`, `and_then`, `filter`, `unwrap_or_else`, and `ok_or` "
            "let you transform optional values without nested `match` blocks, and `?` propagates `None` "
            "in functions returning `Option`."
        ),
        (
            "fn first_upper(words: &[&str]) -> Option<String> {\n"
            "    words.first().map(|w| w.to_uppercase())\n"
            "}\n\n"
            'assert_eq!(first_upper(&["rust"]), Some("RUST".into()));'
        ),
        "https://doc.rust-lang.org/std/option/enum.Option.html",
        ("some", "none", "null safety", "combinators", "unwrap_or"),
    ),
    RustConcept(
        "error-handling",
        "Error handling with Result and ?",
        (
            "Use `Result<T, E>` for recoverable errors. The `?` operator unwraps `Ok(v)` or returns "
            "`Err(e.into())` early, automatically converting error types via `From`. Libraries typically "
            "define structured error enums implementing `std::error::Error` (often via `thiserror`), "
            "while applications commonly use erased context-rich errors (like `anyhow` or `Box<dyn Error>`)."
        ),
        (
            "use std::error::Error;\n\n"
            "fn read_port(path: &str) -> Result<u16, Box<dyn Error>> {\n"
            "    let text = std::fs::read_to_string(path)?;\n"
            "    let port: u16 = text.trim().parse()?;\n"
            "    Ok(port)\n"
            "}"
        ),
        "https://doc.rust-lang.org/book/ch09-02-recoverable-errors-with-result.html",
        (
            "errors",
            "result",
            "question mark operator",
            "try operator",
            "error trait",
        ),
    ),
    RustConcept(
        "pattern-matching",
        "Pattern matching syntax",
        (
            "Patterns destructure tuples, structs, enums, slices, and references in `match`, `let`, "
            "`if let`, and function parameters. Useful features include `|` alternation, `..=` inclusive "
            "ranges, `..` ignoring remaining fields/elements, `@` bindings to test and capture a value "
            "simultaneously, and `if` match guards for extra boolean conditions."
        ),
        (
            "fn classify(nums: &[i32]) -> &'static str {\n"
            "    match nums {\n"
            '        [] => "empty",\n'
            '        [only @ 1..=10] => if *only % 2 == 0 { "small even" } else { "small odd" },\n'
            '        [first, .., last] if first == last => "same ends",\n'
            '        _ => "other",\n'
            "    }\n"
            "}"
        ),
        "https://doc.rust-lang.org/book/ch19-03-pattern-syntax.html",
        (
            "match",
            "destructuring",
            "match guards",
            "at binding",
            "slice patterns",
            "refutable",
        ),
    ),
    RustConcept(
        "panic",
        "Unrecoverable errors and panic!",
        (
            'Call `panic!` (or `.expect("reason")`) only when a program invariant or contract is '
            "broken and continuing would be invalid—not for expected user or I/O failures. By default "
            'panics unwind the stack running `Drop` destructors, or you can set `panic = "abort"` in '
            "`Cargo.toml` for smaller binaries. `std::panic::catch_unwind` can catch unwinding panics at "
            "FFI or thread boundaries, though it is not a general try/catch mechanism."
        ),
        ('fn divide_nonzero(a: i32, b: i32) -> i32 {\n    assert!(b != 0, "divisor must be non-zero");\n    a / b\n}'),
        "https://doc.rust-lang.org/book/ch09-01-unrecoverable-errors-with-panic.html",
        ("panic", "unwind", "abort", "unwrap", "expect", "catch_unwind"),
    ),
    RustConcept(
        "generics",
        "Generics, monomorphization, and const generics",
        (
            "Generic types and functions abstract over types (`<T>`) and compile-time constants "
            "(`<const N: usize>`). Rust compiles generics via monomorphization—generating specialized "
            "machine code for each concrete type used—delivering zero runtime dispatch overhead at the "
            "cost of slightly larger binaries. Use the turbofish `::<T>` when type inference needs help."
        ),
        (
            "fn pad<T: Copy, const N: usize>(value: T) -> [T; N] {\n"
            "    [value; N]\n"
            "}\n\n"
            'let parsed = "42".parse::<u32>().unwrap();\n'
            "let arr = pad::<u32, 3>(parsed);"
        ),
        "https://doc.rust-lang.org/book/ch10-01-syntax.html",
        (
            "generic",
            "monomorphization",
            "turbofish",
            "const generics",
            "zero cost",
        ),
    ),
    RustConcept(
        "traits",
        "Traits, bounds, and coherence",
        (
            "Traits define shared behavior across types, optionally with default method implementations. "
            "Use trait bounds (`T: Display + Clone` or `where` clauses) to constrain generics, and "
            "`impl Trait` in argument position (sugar for a generic) or return position (an opaque "
            "concrete type). The orphan rule prevents implementing an external trait on an external type "
            "to guarantee crate-wide coherence."
        ),
        (
            "trait Summary {\n"
            "    fn title(&self) -> &str;\n"
            '    fn preview(&self) -> String { format!("Read: {}", self.title()) }\n'
            "}\n\n"
            "fn notify(item: &impl Summary) {\n"
            '    println!("{}", item.preview());\n'
            "}"
        ),
        "https://doc.rust-lang.org/book/ch10-02-traits.html",
        (
            "trait bounds",
            "impl trait",
            "interfaces",
            "where clause",
            "orphan rule",
            "coherence",
        ),
    ),
    RustConcept(
        "trait-objects",
        "Trait objects (dyn Trait) and dynamic dispatch",
        (
            "A trait object (`&dyn Trait`, `Box<dyn Trait>`) erases the concrete type and dispatches "
            "method calls at runtime through a vtable pointer, allowing heterogeneous collections like "
            "`Vec<Box<dyn Draw>>`. A trait must be dyn-compatible (formerly object-safe)—meaning its "
            "methods cannot return `Self` by value or have generic type parameters—to be used as `dyn`."
        ),
        (
            "trait Speak { fn speak(&self) -> &'static str; }\n"
            'struct Dog; impl Speak for Dog { fn speak(&self) -> &\'static str { "woof" } }\n'
            'struct Cat; impl Speak for Cat { fn speak(&self) -> &\'static str { "meow" } }\n\n'
            "let pets: Vec<Box<dyn Speak>> = vec![Box::new(Dog), Box::new(Cat)];"
        ),
        "https://doc.rust-lang.org/book/ch18-02-trait-objects.html",
        (
            "dyn",
            "dyn trait",
            "dynamic dispatch",
            "vtable",
            "object safety",
            "dyn compatible",
        ),
    ),
    RustConcept(
        "associated-types",
        "Associated types and GATs",
        (
            "An associated type (`type Item;`) specifies a single output type per trait implementation "
            "(like `Iterator::Item`), avoiding extra type parameters at every call site. Generic "
            "associated types (GATs, like `type Item<'a>`) let associated types themselves carry "
            "lifetime or type parameters, enabling patterns like lending iterators."
        ),
        ("trait LendingIter {\n    type Item<'a> where Self: 'a;\n    fn next(&mut self) -> Option<Self::Item<'_>>;\n}"),
        "https://doc.rust-lang.org/book/ch20-02-advanced-traits.html",
        (
            "associated type",
            "gat",
            "generic associated types",
            "lending iterator",
        ),
    ),
    RustConcept(
        "derive-and-common-traits",
        "Derivable and standard library traits",
        (
            "Use `#[derive(...)]` to auto-generate standard traits: `Debug` (`{:?}` formatting), "
            "`Clone`/`Copy`, `PartialEq`/`Eq` (equivalence), `PartialOrd`/`Ord` (ordering), `Hash` "
            "(for `HashMap`/`HashSet` keys), and `Default`. Implement `Display` manually for user-facing "
            "output, which also automatically grants `.to_string()` via a blanket `ToString` impl."
        ),
        (
            "#[derive(Debug, Clone, PartialEq, Eq, Hash, Default)]\n"
            "struct Tag {\n"
            "    name: String,\n"
            "}\n\n"
            "let empty = Tag::default();\n"
            'println!("{empty:?}");'
        ),
        "https://doc.rust-lang.org/book/appendix-03-derivable-traits.html",
        (
            "derive",
            "debug",
            "display",
            "partialeq",
            "eq",
            "ord",
            "hash",
            "default",
        ),
    ),
    RustConcept(
        "conversions",
        "Type conversions (From, Into, TryFrom, AsRef)",
        (
            "Implement `From<T>` for infallible value-to-value conversions—the standard library provides "
            "the reciprocal `Into<U>` automatically. Implement `TryFrom<T>` when conversion can fail "
            "(returning `Result`). For cheap reference-to-reference views in generic APIs (like accepting "
            "`&str`, `String`, or `PathBuf`), bound parameters on `AsRef<Path>` or `AsRef<str>`."
        ),
        (
            "use std::path::Path;\n\n"
            "fn file_exists(p: impl AsRef<Path>) -> bool {\n"
            "    p.as_ref().exists()\n"
            "}\n\n"
            "let byte = u8::try_from(200_i32).unwrap();"
        ),
        "https://doc.rust-lang.org/rust-by-example/conversion/from_into.html",
        (
            "from",
            "into",
            "tryfrom",
            "tryinto",
            "asref",
            "asmut",
            "borrow trait",
        ),
    ),
    RustConcept(
        "deref-coercion",
        "Deref and deref coercion",
        (
            "Implementing `Deref` (and `DerefMut`) lets a smart pointer behave like a reference to its "
            "inner target. Rust automatically inserts deref coercions at function and method call sites—"
            "for example converting `&String` to `&str` or `&Vec<T>` to `&[T]`. Reserve `Deref` for "
            "smart-pointer types rather than simulating OOP inheritance."
        ),
        (
            "use std::ops::Deref;\n\n"
            "struct MyBox<T>(T);\n"
            "impl<T> Deref for MyBox<T> {\n"
            "    type Target = T;\n"
            "    fn deref(&self) -> &T { &self.0 }\n"
            "}\n\n"
            'let b = MyBox(String::from("rust"));\n'
            "let s: &str = &b; // MyBox<String> -> &String -> &str"
        ),
        "https://doc.rust-lang.org/book/ch15-02-deref.html",
        ("deref", "derefmut", "coercion", "smart pointer coercion"),
    ),
    RustConcept(
        "newtype-and-type-aliases",
        "Newtype pattern vs type aliases",
        (
            "A `type` alias (`type Meters = f64;`) is purely a synonym—the compiler treats `Meters` and "
            "`f64` identically. A newtype tuple struct (`struct Meters(f64);`) creates a distinct zero-cost "
            "type that prevents unit mix-ups and lets you implement external traits on wrapped external "
            "types while respecting the orphan rule."
        ),
        (
            "struct Meters(f64);\n"
            "struct Seconds(f64);\n\n"
            "fn speed(d: Meters, t: Seconds) -> f64 {\n"
            "    d.0 / t.0 // cannot accidentally swap arguments\n"
            "}"
        ),
        "https://doc.rust-lang.org/book/ch20-03-advanced-types.html",
        ("newtype", "type alias", "wrapper type", "domain modeling"),
    ),
    RustConcept(
        "sized-and-dst",
        "Sized, ?Sized, and dynamically sized types",
        (
            "Types whose byte size is known at compile time automatically implement `Sized`. Generic "
            "parameters carry an implicit `T: Sized` bound; opt out with `T: ?Sized` to accept "
            "dynamically sized types (DSTs) like `str`, `[T]`, or `dyn Trait` behind a reference or "
            "smart pointer (`&T`, `Box<T>`, `Arc<T>`)."
        ),
        ('fn print_debug<T: std::fmt::Debug + ?Sized>(value: &T) {\n    println!("{value:?}");\n}\n\nprint_debug("works on unsized str");'),
        "https://doc.rust-lang.org/reference/dynamically-sized-types.html",
        ("sized", "unsized", "dst", "dynamically sized types"),
    ),
    RustConcept(
        "zero-sized-types",
        "Zero-sized types and the typestate pattern",
        (
            "Types with no data fields (like `()` or `struct Locked;`) occupy 0 bytes at runtime and "
            "optimize away completely. Combining zero-sized state markers with `PhantomData` enables "
            "the typestate pattern, encoding state-machine transitions in the type system so invalid "
            "operations fail to compile instead of failing at runtime."
        ),
        (
            "use std::marker::PhantomData;\n\n"
            "struct Draft; struct Published;\n"
            "struct Post<State> { body: String, _s: PhantomData<State> }\n\n"
            "impl Post<Draft> {\n"
            "    fn publish(self) -> Post<Published> {\n"
            "        Post { body: self.body, _s: PhantomData }\n"
            "    }\n"
            "}"
        ),
        "https://doc.rust-lang.org/nomicon/exotic-sizes.html#zero-sized-types-zsts",
        ("zst", "typestate", "state machine", "zero sized"),
    ),
    RustConcept(
        "collections",
        "Standard collections and the Entry API",
        (
            "The standard library provides heap-allocated collections: `Vec<T>` (contiguous growable "
            "array), `VecDeque<T>` (ring-buffer queue), `HashMap<K, V>` / `HashSet<T>` (SipHash-protected "
            "hash tables), `BTreeMap<K, V>` / `BTreeSet<T>` (sorted maps/sets), and `BinaryHeap<T>`. "
            "Use the map `.entry(k)` API to insert or update in a single lookup."
        ),
        (
            "use std::collections::HashMap;\n\n"
            "let mut counts: HashMap<&str, usize> = HashMap::new();\n"
            'for word in "rust is fast and rust is safe".split_whitespace() {\n'
            "    *counts.entry(word).or_insert(0) += 1;\n"
            "}"
        ),
        "https://doc.rust-lang.org/book/ch08-00-common-collections.html",
        ("vec", "hashmap", "btreemap", "hashset", "vecdeque", "entry api"),
    ),
    RustConcept(
        "closures",
        "Closures (Fn, FnMut, FnOnce)",
        (
            "Closures are anonymous functions that capture variables from their environment by the least "
            "restrictive mode needed: shared borrow (`Fn`), mutable borrow (`FnMut`), or by value (`FnOnce`). "
            "Prefix with `move` to force ownership transfer into the closure—essential when sending "
            "closures to threads or returning them from functions."
        ),
        ("fn apply_twice<F: FnMut()>(mut f: F) {\n    f();\n    f();\n}\n\nlet mut n = 0;\napply_twice(|| n += 1);\nassert_eq!(n, 2);"),
        "https://doc.rust-lang.org/book/ch13-01-closures.html",
        ("closure", "fn", "fnmut", "fnonce", "move closure", "lambda"),
    ),
    RustConcept(
        "iterators",
        "Iterators, adapters, and IntoIterator",
        (
            "Iterators implement `Iterator::next(&mut self) -> Option<Self::Item>` and are lazy: adapters "
            "like `map`, `filter`, `flat_map`, `zip`, and `enumerate` do nothing until driven by a "
            "consumer (`collect`, `fold`, `sum`, `find`, `for_each`). Collections expose `.iter()` (`&T`), "
            "`.iter_mut()` (`&mut T`), and `.into_iter()` (`T`). `collect()` can even short-circuit into "
            "`Result<Vec<T>, E>`."
        ),
        (
            'let parsed: Result<Vec<i32>, _> = ["1", "2", "3"]\n'
            "    .into_iter()\n"
            "    .map(str::parse::<i32>)\n"
            "    .collect();\n"
            "assert_eq!(parsed, Ok(vec![1, 2, 3]));"
        ),
        "https://doc.rust-lang.org/book/ch13-02-iterators.html",
        (
            "iterator adapters",
            "map",
            "filter",
            "collect",
            "intoiterator",
            "fold",
        ),
    ),
    RustConcept(
        "smart-pointers",
        "Smart pointers (Box, Rc, Arc, Weak)",
        (
            "`Box<T>` provides single-owner heap allocation (for recursive types, large values, or "
            "`Box<dyn Trait>`). `Rc<T>` enables shared single-threaded ownership via reference counting, "
            "while `Arc<T>` uses atomic reference counting for sharing across threads. Use `Weak<T>` "
            "(downgraded from `Rc`/`Arc`) to break parent-child reference cycles and prevent memory leaks."
        ),
        (
            "use std::rc::{Rc, Weak};\n\n"
            'let strong = Rc::new(String::from("node"));\n'
            "let weak: Weak<String> = Rc::downgrade(&strong);\n"
            'assert_eq!(weak.upgrade().as_deref().map(String::as_str), Some("node"));'
        ),
        "https://doc.rust-lang.org/book/ch15-00-smart-pointers.html",
        (
            "box",
            "rc",
            "arc",
            "weak",
            "heap allocation",
            "reference counting",
            "reference cycle",
        ),
    ),
    RustConcept(
        "interior-mutability",
        "Interior mutability (Cell, RefCell, OnceLock)",
        (
            "Interior mutability allows mutating data behind a shared `&T` reference using `UnsafeCell<T>` "
            "under the hood. Single-threaded `Cell<T>` copies/replaces `Copy` values with zero overhead, "
            "while `RefCell<T>` enforces Rust's borrowing rules at runtime (panicking on violation). For "
            "lazy one-time initialization, use `OnceCell<T>` (single-threaded) or `OnceLock<T>` / "
            "`LazyLock<T>` (thread-safe)."
        ),
        (
            "use std::cell::RefCell;\n"
            "use std::sync::OnceLock;\n\n"
            "let log = RefCell::new(Vec::new());\n"
            'log.borrow_mut().push("started");\n\n'
            "static CONFIG: OnceLock<String> = OnceLock::new();\n"
            'let cfg = CONFIG.get_or_init(|| "default".into());'
        ),
        "https://doc.rust-lang.org/book/ch15-05-interior-mutability.html",
        (
            "refcell",
            "cell",
            "borrowmut",
            "unsafecell",
            "oncelock",
            "lazylock",
            "runtime borrowing",
        ),
    ),
    RustConcept(
        "cow",
        "Clone-on-write with Cow<'a, B>",
        (
            "`std::borrow::Cow<'a, B>` is an enum (`Borrowed(&'a B)` or `Owned(<B as ToOwned>::Owned)`) "
            "that lets a function return a borrowed slice in the common case and allocate an owned copy "
            "only when modification is needed. Calling `.to_mut()` clones lazily on first mutation."
        ),
        (
            "use std::borrow::Cow;\n\n"
            "fn normalize_spaces(s: &str) -> Cow<'_, str> {\n"
            '    if s.contains("  ") {\n'
            '        Cow::Owned(s.replace("  ", " "))\n'
            "    } else {\n"
            "        Cow::Borrowed(s)\n"
            "    }\n"
            "}"
        ),
        "https://doc.rust-lang.org/std/borrow/enum.Cow.html",
        ("clone on write", "borrowed", "owned", "toowned"),
    ),
    RustConcept(
        "pin-and-unpin",
        "Pin<P> and Unpin",
        (
            "`Pin<P>` guarantees that a value behind pointer `P` will not be moved in memory before it "
            "is dropped—essential for self-referential structures such as compiler-generated `async` "
            "state machines. Most ordinary types automatically implement the safe marker trait `Unpin`, "
            "meaning they can still be moved freely even when pinned; types containing `PhantomPinned` "
            "opt out (`!Unpin`)."
        ),
        (
            "use std::pin::pin;\n\n"
            "async fn work() -> i32 { 7 }\n\n"
            "// Stack-pinning a `!Unpin` future safely:\n"
            "let fut = pin!(work());\n"
            "let _ = fut; // type is Pin<&mut impl Future<Output = i32>>"
        ),
        "https://doc.rust-lang.org/std/pin/index.html",
        ("pin", "unpin", "phantompinned", "self referential"),
    ),
    RustConcept(
        "concurrency",
        "Threads, Send, Sync, and scoped threads",
        (
            "`Send` marks types safe to transfer ownership to another thread; `Sync` marks types safe "
            "to share via `&T` across threads (`T: Sync` iff `&T: Send`). Both are auto-traits derived "
            "by the compiler (`Rc` and `RefCell` are intentionally `!Send`/`!Sync`). Use "
            "`std::thread::scope` when threads need to borrow non-`'static` stack data safely."
        ),
        (
            "let numbers = vec![1, 2, 3, 4];\n"
            "std::thread::scope(|s| {\n"
            '    s.spawn(|| println!("len = {}", numbers.len()));\n'
            '    s.spawn(|| println!("sum = {}", numbers.iter().sum::<i32>()));\n'
            "});"
        ),
        "https://doc.rust-lang.org/book/ch16-00-concurrency.html",
        (
            "threads",
            "send",
            "sync",
            "data races",
            "scoped threads",
            "fearless concurrency",
        ),
    ),
    RustConcept(
        "channels",
        "Message passing with channels",
        (
            "`std::sync::mpsc` provides multi-producer, single-consumer channels (`channel()` unbounded "
            "and `sync_channel(bound)` with backpressure). Sending a value moves ownership across the "
            "channel so the sender can no longer mutate it, eliminating shared-memory data races. "
            "Dropping all senders closes the channel and terminates receiver iteration."
        ),
        (
            "use std::sync::mpsc;\n\n"
            "let (tx, rx) = mpsc::channel();\n"
            "std::thread::spawn(move || {\n"
            '    tx.send("hello from worker").unwrap();\n'
            "});\n"
            'assert_eq!(rx.recv().unwrap(), "hello from worker");'
        ),
        "https://doc.rust-lang.org/book/ch16-02-message-passing.html",
        (
            "mpsc",
            "channel",
            "sync_channel",
            "message passing",
            "sender",
            "receiver",
        ),
    ),
    RustConcept(
        "shared-state",
        "Shared state (Mutex, RwLock, Arc)",
        (
            "Unlike C/C++, a Rust `Mutex<T>` wraps the protected data directly so you cannot access `T` "
            "without acquiring the lock, and the `MutexGuard` releases the lock automatically on `Drop`. "
            "Pair with `Arc<Mutex<T>>` to share across threads, or `RwLock<T>` for many concurrent "
            "readers and occasional writers. Locks become poisoned if a thread panics while holding them."
        ),
        (
            "use std::sync::{Arc, Mutex};\n\n"
            "let counter = Arc::new(Mutex::new(0));\n"
            "let c = Arc::clone(&counter);\n"
            "std::thread::spawn(move || { *c.lock().unwrap() += 1; }).join().unwrap();\n"
            "assert_eq!(*counter.lock().unwrap(), 1);"
        ),
        "https://doc.rust-lang.org/book/ch16-03-shared-state.html",
        (
            "mutex",
            "rwlock",
            "arc mutex",
            "lock poisoning",
            "deadlock",
            "condvar",
        ),
    ),
    RustConcept(
        "atomics",
        "Atomic types and memory ordering",
        (
            "Types in `std::sync::atomic` (`AtomicBool`, `AtomicUsize`, `AtomicPtr`, etc.) allow "
            "lock-free shared mutation across threads. Every operation takes a `Ordering` controlling "
            "cross-thread visibility: `Relaxed` (atomic only, no ordering), `Acquire`/`Release` "
            "(synchronizes-with pairs for publishing data), and `SeqCst` (single total global order)."
        ),
        (
            "use std::sync::atomic::{AtomicUsize, Ordering};\n\n"
            "static REQUESTS: AtomicUsize = AtomicUsize::new(0);\n"
            "let prev = REQUESTS.fetch_add(1, Ordering::Relaxed);\n"
            "let current = REQUESTS.load(Ordering::Acquire);\n"
            "assert!(current > prev);"
        ),
        "https://doc.rust-lang.org/std/sync/atomic/index.html",
        (
            "atomic",
            "memory ordering",
            "relaxed",
            "acquire",
            "release",
            "seqcst",
            "lock free",
        ),
    ),
    RustConcept(
        "async",
        "Async, await, and Futures",
        (
            "An `async fn` compiles into a lazy state machine implementing `Future<Output = T>`; "
            "nothing executes until polled by an executor/runtime (such as Tokio or Smol). `.await` "
            "yields control back to the runtime when a future returns `Poll::Pending` instead of "
            "blocking the OS thread. Never run long CPU work or blocking I/O directly on an async "
            "worker thread—offload it with `spawn_blocking`."
        ),
        ("async fn fetch_value() -> u32 {\n    42\n}\n\nasync fn doubled() -> u32 {\n    fetch_value().await * 2\n}"),
        "https://doc.rust-lang.org/book/ch17-01-futures-and-syntax.html",
        (
            "futures",
            "await",
            "asynchronous",
            "tokio",
            "poll",
            "executor",
            "runtime",
        ),
    ),
    RustConcept(
        "modules-and-visibility",
        "Modules, crates, and visibility",
        (
            "A crate is the compilation unit (binary `src/main.rs` or library `src/lib.rs`). `mod foo;` "
            "declares a submodule loaded from `foo.rs` or `foo/mod.rs`. Everything is private to its "
            "module and descendants by default; expose items with `pub`, `pub(crate)`, or `pub(super)`, "
            "and flatten public APIs with `pub use` re-exports."
        ),
        ("mod network {\n    pub(crate) fn connect() {}\n    fn internal_handshake() {}\n}\n\npub use network::connect;"),
        "https://doc.rust-lang.org/book/ch07-02-defining-modules-to-control-scope-and-privacy.html",
        ("mod", "pub", "pub crate", "use", "re-export", "visibility", "crate"),
    ),
    RustConcept(
        "cargo-and-crates",
        "Cargo, workspaces, and feature flags",
        (
            "Cargo manages dependencies (`Cargo.toml`), reproducible builds (`Cargo.lock`), compilation "
            "profiles (`dev`/`release`), and multi-crate workspaces sharing one `target/` directory and "
            "lockfile. Cargo features enable optional dependencies and conditional code—features should "
            "always be additive so feature unification across dependencies never breaks builds."
        ),
        ('[package]\nname = "my_app"\nversion = "0.1.0"\nedition = "2024"\n\n[features]\ndefault = []\nserde = ["dep:serde"]'),
        "https://doc.rust-lang.org/cargo/reference/manifest.html",
        (
            "cargo",
            "cargo.toml",
            "workspace",
            "features",
            "dependencies",
            "semver",
        ),
    ),
    RustConcept(
        "testing",
        "Unit, integration, and documentation tests",
        (
            "Unit tests live alongside code inside `#[cfg(test)] mod tests` and can test private items; "
            "integration tests live in `tests/*.rs` and exercise only the public API. Code blocks in "
            "`///` doc comments are compiled and executed by `cargo test` as doc-tests. Mark expected "
            'panics with `#[should_panic(expected = "...")]` and slow tests with `#[ignore]`.'
        ),
        (
            "pub fn add(a: i32, b: i32) -> i32 { a + b }\n\n"
            "#[cfg(test)]\n"
            "mod tests {\n"
            "    use super::*;\n\n"
            "    #[test]\n"
            "    fn adds_numbers() {\n"
            "        assert_eq!(add(2, 3), 5);\n"
            "    }\n"
            "}"
        ),
        "https://doc.rust-lang.org/book/ch11-01-writing-tests.html",
        (
            "test",
            "cargo test",
            "unit test",
            "integration test",
            "doctest",
            "should_panic",
        ),
    ),
    RustConcept(
        "macros",
        "Declarative and procedural macros",
        (
            "Macros expand AST tokens at compile time. Declarative macros (`macro_rules!`) match token "
            "patterns using fragment specifiers (`expr`, `ident`, `ty`, `tt`) and are hygienic for local "
            "variables. Procedural macros live in a `proc-macro = true` crate and come in three forms: "
            "custom `#[derive]`, attribute macros (`#[route]`), and function-like macros (`sql!(...)`)."
        ),
        (
            "macro_rules! map {\n"
            "    ($($k:expr => $v:expr),* $(,)?) => {{\n"
            "        let mut m = std::collections::HashMap::new();\n"
            "        $(m.insert($k, $v);)*\n"
            "        m\n"
            "    }};\n"
            "}\n\n"
            'let m = map!("a" => 1, "b" => 2);'
        ),
        "https://doc.rust-lang.org/book/ch20-05-macros.html",
        (
            "macro_rules",
            "proc macro",
            "procedural macro",
            "hygiene",
            "metaprogramming",
        ),
    ),
    RustConcept(
        "attributes-and-cfg",
        "Attributes and conditional compilation (#[cfg])",
        (
            "Attributes attach metadata to items or crates (`#![...]` inner vs `#[...]` outer). "
            "`#[cfg(...)]` conditionally compiles code by target OS, architecture, feature flag, or "
            "`test`. Common attributes include `#[must_use]` (warns if return value is ignored), "
            "`#[allow(...)]`/`#[deny(...)]` for lints, and `#[inline]` as an optimization hint."
        ),
        (
            '#[must_use = "ignoring the result discards the validation outcome"]\n'
            "fn is_valid(x: i32) -> bool { x > 0 }\n\n"
            '#[cfg(target_os = "linux")]\n'
            'fn platform() -> &\'static str { "linux" }'
        ),
        "https://doc.rust-lang.org/reference/conditional-compilation.html",
        (
            "cfg",
            "attributes",
            "must_use",
            "lints",
            "conditional compilation",
            "inline",
        ),
    ),
    RustConcept(
        "unsafe",
        "Unsafe Rust and safety invariants",
        (
            "An `unsafe` block does not disable the borrow checker—it only unlocks five operations: "
            "dereferencing raw pointers, calling `unsafe` functions/FFI, accessing/mutating `static mut`, "
            "implementing `unsafe` traits (`Send`/`Sync`), and reading `union` fields. Encapsulate "
            "`unsafe` inside small, sound safe abstractions and document invariants with `// SAFETY:`."
        ),
        (
            "let value = 10;\n"
            "let pointer = &value as *const i32;\n\n"
            "// SAFETY: `pointer` is aligned, non-null, and points to live `value`.\n"
            "let copied = unsafe { *pointer };\n"
            "assert_eq!(copied, 10);"
        ),
        "https://doc.rust-lang.org/book/ch20-01-unsafe-rust.html",
        ("raw pointers", "unsafe block", "safety invariants", "soundness"),
    ),
    RustConcept(
        "ffi",
        "Foreign Function Interface (FFI)",
        (
            'Rust interoperates with C ABIs using `extern "C"` blocks and functions, `#[repr(C)]` '
            "data layouts, and `std::ffi::{CStr, CString, c_int, c_char}`. Export Rust functions to C "
            'with `#[unsafe(no_mangle)] pub extern "C" fn` (or `#[no_mangle]` in pre-2024 editions). '
            'Never let a Rust panic unwind across an `extern "C"` boundary.'
        ),
        (
            "use std::ffi::c_int;\n\n"
            'unsafe extern "C" {\n'
            "    fn abs(input: c_int) -> c_int;\n"
            "}\n\n"
            "// SAFETY: `abs` is a standard C function safe for non-MIN inputs.\n"
            "let positive = unsafe { abs(-3) };"
        ),
        "https://doc.rust-lang.org/nomicon/ffi.html",
        ("extern c", "cstr", "cstring", "no_mangle", "abi", "c interop"),
    ),
    RustConcept(
        "memory-layout",
        "Memory layout and #[repr(...)]",
        (
            "By default (`#[repr(Rust)]`), the compiler may reorder struct fields to minimize padding "
            "and makes no ABI layout guarantees. Use `#[repr(C)]` for C-compatible field order, "
            "`#[repr(transparent)]` so a single-field wrapper has the exact ABI of its inner type, "
            "`#[repr(u8)]` for explicit enum discriminants, and `std::mem::{size_of, align_of}` to inspect."
        ),
        ("#[repr(C)]\nstruct Header {\n    version: u8,\n    flags: u8,\n    length: u16,\n}\n\nassert_eq!(std::mem::size_of::<Header>(), 4);"),
        "https://doc.rust-lang.org/reference/type-layout.html",
        (
            "repr",
            "repr c",
            "repr transparent",
            "alignment",
            "padding",
            "size_of",
        ),
    ),
    RustConcept(
        "undefined-behavior",
        "Undefined behavior, MaybeUninit, and Miri",
        (
            "In `unsafe` Rust, violating aliasing rules (creating overlapping `&mut T`), dereferencing "
            "dangling/misaligned pointers, data races, or producing invalid bit patterns (like a `bool` "
            "that isn't 0 or 1 or reading uninitialized memory) is immediate undefined behavior (UB). "
            "Use `MaybeUninit<T>` for uninitialized buffers and test `unsafe` code under `cargo miri test`."
        ),
        (
            "use std::mem::MaybeUninit;\n\n"
            "let mut slot = MaybeUninit::<u32>::uninit();\n"
            "slot.write(123);\n"
            "// SAFETY: `slot` was initialized on the previous line.\n"
            "let value = unsafe { slot.assume_init() };\n"
            "assert_eq!(value, 123);"
        ),
        "https://doc.rust-lang.org/reference/behavior-considered-undefined.html",
        (
            "ub",
            "maybeuninit",
            "miri",
            "uninitialized memory",
            "validity invariant",
        ),
    ),
    RustConcept(
        "editions",
        "Rust editions (2015, 2018, 2021, 2024)",
        (
            'Editions are opt-in language milestones released every ~3 years (set via `edition = "2024"` '
            "in `Cargo.toml`) that allow small syntax/ergonomic improvements without breaking the "
            "ecosystem. Crates on different editions interoperate seamlessly in the same dependency graph, "
            "and `cargo fix --edition` automates most migrations."
        ),
        (
            "// Rust 2024 highlights:\n"
            "// - `gen` is a reserved keyword\n"
            '// - `unsafe extern "C" { ... }` required for extern blocks\n'
            "// - `#[unsafe(no_mangle)]` for unsafe attributes\n"
            "// - RPIT (`impl Trait`) lifetime capture rules (`use<...>`) simplified"
        ),
        "https://doc.rust-lang.org/edition-guide/editions/index.html",
        (
            "edition",
            "rust 2021",
            "rust 2024",
            "cargo fix",
            "backwards compatibility",
        ),
    ),
)


__all__ = (
    "COLLECTION_COMPLEXITY",
    "COMPLEXITY_DB",
    "EDITIONS_DB",
    "EDITION_SUMMARIES",
    "GOTCHAS",
    "GOTCHAS_DB",
    "IDIOMS",
    "IDIOMS_DB",
    "KNOWLEDGE",
    "PRIMITIVE_TYPES",
    "SYNTAX",
    "SYNTAX_DB",
    "ComplexityInfo",
    "EditionInfo",
    "GotchaInfo",
    "IdiomInfo",
    "RustConcept",
    "RustReference",
    "RustTip",
    "SyntaxInfo",
    "all_keywords",
    "keyword_kind",
)
