# extensions/rtfm/rust/knowledge/extra.py

from __future__ import annotations

from dataclasses import dataclass

__all__ = (
    "COMPLEXITY_DB",
    "EDITIONS_DB",
    "GOTCHAS_DB",
    "IDIOMS_DB",
    "PRIMITIVE_TYPES",
    "SYNTAX_DB",
    "ComplexityInfo",
    "EditionInfo",
    "GotchaInfo",
    "IdiomInfo",
    "SyntaxInfo",
    "all_keywords",
    "keyword_kind",
)


@dataclass(frozen=True, slots=True)
class GotchaInfo:
    key: str
    title: str
    summary: str
    bad: str
    good: str
    why: str
    aliases: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class IdiomInfo:
    key: str
    title: str
    summary: str
    example: str
    notes: str | None = None
    since: str | None = None
    aliases: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class SyntaxInfo:
    key: str
    symbol: str
    title: str
    category: str
    summary: str
    example: str
    doc: str  # relative to https://doc.rust-lang.org/
    aliases: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ComplexityInfo:
    key: str
    title: str
    category: str
    summary: str
    rows: tuple[tuple[str, str], ...]
    notes: tuple[str, ...]
    example: str
    aliases: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class EditionInfo:
    key: str
    title: str
    since: str
    released: str
    summary: str
    highlights: tuple[str, ...]
    aliases: tuple[str, ...] = ()


STRICT_KEYWORDS = frozenset(
    {
        "as",
        "break",
        "const",
        "continue",
        "crate",
        "else",
        "enum",
        "extern",
        "false",
        "fn",
        "for",
        "if",
        "impl",
        "in",
        "let",
        "loop",
        "match",
        "mod",
        "move",
        "mut",
        "pub",
        "ref",
        "return",
        "self",
        "Self",
        "static",
        "struct",
        "super",
        "trait",
        "true",
        "type",
        "unsafe",
        "use",
        "where",
        "while",
    }
)
EDITION_KEYWORDS = {
    "async": "2018",
    "await": "2018",
    "dyn": "2018",
    "try": "2018 (reserved)",
    "gen": "2024 (reserved)",
}
RESERVED_KEYWORDS = frozenset(
    {
        "abstract",
        "become",
        "box",
        "do",
        "final",
        "macro",
        "override",
        "priv",
        "typeof",
        "unsized",
        "virtual",
        "yield",
        "try",
        "gen",
    }
)
WEAK_KEYWORDS = frozenset({"macro_rules", "union", "raw", "safe", "'static"})


def all_keywords() -> frozenset[str]:
    return STRICT_KEYWORDS | RESERVED_KEYWORDS | WEAK_KEYWORDS | frozenset(EDITION_KEYWORDS)


def keyword_kind(name: str) -> tuple[str, str | None]:
    """Return ``(category, edition note)`` for a keyword."""
    edition = EDITION_KEYWORDS.get(name)
    if name in WEAK_KEYWORDS:
        return "Weak Keyword", edition
    if name in RESERVED_KEYWORDS:
        return "Reserved Keyword", edition
    if name in EDITION_KEYWORDS or name in STRICT_KEYWORDS:
        return "Strict Keyword", edition
    return "Keyword", edition


PRIMITIVE_TYPES = (
    "bool",
    "char",
    "str",
    "slice",
    "array",
    "tuple",
    "unit",
    "pointer",
    "reference",
    "fn",
    "never",
    "f16",
    "f32",
    "f64",
    "f128",
    "i8",
    "i16",
    "i32",
    "i64",
    "i128",
    "isize",
    "u8",
    "u16",
    "u32",
    "u64",
    "u128",
    "usize",
)


GOTCHAS_DB: tuple[GotchaInfo, ...] = (
    GotchaInfo(
        key="string-indexing",
        title="Indexing a String with an integer",
        summary="`s[0]` does not compile: strings are UTF-8, not arrays of characters.",
        bad="""let s = String::from("héllo");
let first = s[0]; // error[E0277]: the type `str` cannot be indexed by `{integer}`""",
        good="""let first = s.chars().next();   // Some('h')
let prefix = s.get(0..1);       // Some("h"); None if not on a char boundary
let byte = s.as_bytes()[0];     // u8, if you really want raw bytes""",
        why="One `char` takes 1 to 4 bytes, so integer indexing would be O(n) or split a character. Slicing `&s[a..b]` is allowed but panics off a char boundary.",
        aliases=("string-index", "str-index", "utf8"),
    ),
    GotchaInfo(
        key="use-after-move",
        title="Using a value after it was moved",
        summary="Passing a non-`Copy` value by value hands over ownership.",
        bad="""let names = vec![String::from("a")];
consume(names);
println!("{}", names.len()); // error[E0382]: borrow of moved value: `names`""",
        good="""fn inspect(names: &[String]) {}
inspect(&names);            // borrow instead of moving
consume(names.clone());     // or clone when you need an owned copy""",
        why="Each value has exactly one owner. Moving transfers it, and the old binding is no longer usable. Prefer borrowing; clone only when you must.",
        aliases=("moved-value", "move", "ownership"),
    ),
    GotchaInfo(
        key="borrow-while-mutating",
        title="Holding a reference while mutating",
        summary="You cannot push to a Vec while a reference into it is alive.",
        bad="""let mut v = vec![1, 2, 3];
let first = &v[0];
v.push(4);                 // error[E0502]: cannot borrow `v` as mutable
println!("{first}");""",
        good="""let mut v = vec![1, 2, 3];
let first = v[0];          // copy the value out (i32 is Copy)
v.push(4);
println!("{first}");""",
        why="`push` may reallocate, which would leave `first` dangling. The borrow checker rejects that at compile time. Shorten the borrow, copy the data out, or use indices.",
        aliases=("borrowck", "mutable-borrow", "iterator-invalidation"),
    ),
    GotchaInfo(
        key="integer-overflow",
        title="Integer overflow differs by build profile",
        summary="Arithmetic overflow panics in debug builds but wraps in release builds.",
        bad="""let x: u8 = 255;
let y = x + 1; // debug: panic 'attempt to add with overflow'; release: 0""",
        good="""x.checked_add(1);      // None
x.wrapping_add(1);     // 0
x.saturating_add(1);   // 255
x.overflowing_add(1);  // (0, true)""",
        why="Overflow checks cost performance, so release builds disable them by default. Be explicit about the behaviour you want with the `checked_`, `wrapping_`, `saturating_` and `overflowing_` families.",
        aliases=("overflow", "arithmetic", "wrapping"),
    ),
    GotchaInfo(
        key="blocking-in-async",
        title="Blocking inside async code",
        summary="Blocking calls stall the executor; std guards held across `.await` make futures `!Send`.",
        bad="""async fn handler(m: &std::sync::Mutex<u32>) {
    std::thread::sleep(Duration::from_secs(1)); // blocks a runtime thread
    let guard = m.lock().unwrap();
    other().await;                               // guard held across .await
}""",
        good="""async fn handler(m: &std::sync::Mutex<u32>) {
    tokio::time::sleep(Duration::from_secs(1)).await;
    { let guard = m.lock().unwrap(); /* use it */ } // dropped before awaiting
    other().await;
}
// or use tokio::sync::Mutex when the lock must span an .await""",
        why="Async tasks share a small pool of threads. Blocking one starves the others, and `std::sync::MutexGuard` is not `Send`, so spawning such a future fails to compile.",
        aliases=("async-blocking", "mutex-await", "spawn-blocking"),
    ),
    GotchaInfo(
        key="lazy-iterators",
        title="Iterator adapters do nothing until consumed",
        summary="`map` alone never runs; you need a consumer.",
        bad="""v.iter().map(|x| println!("{x}")); // warning: unused `Map` that must be used""",
        good="""for x in &v { println!("{x}"); }
v.iter().for_each(|x| println!("{x}"));
let out: Vec<_> = v.iter().map(|x| x * 2).collect();""",
        why="Iterators are lazy. Adapters build a pipeline, and only consumers like `collect`, `sum`, `for` or `for_each` drive it.",
        aliases=("iterator", "map", "lazy"),
    ),
    GotchaInfo(
        key="thread-move-closure",
        title="Closures passed to threads need `move`",
        summary="`thread::spawn` requires `'static`, so the closure must own what it uses.",
        bad="""let data = vec![1, 2, 3];
let h = thread::spawn(|| println!("{data:?}")); // error[E0373]: closure may outlive the current function""",
        good="""let data = vec![1, 2, 3];
let h = thread::spawn(move || println!("{data:?}"));
// share between threads with Arc: Arc::clone(&data)""",
        why="A spawned thread can outlive the function that created it, so it cannot borrow locals. Use `move` for ownership, `Arc` for sharing, or `thread::scope` to borrow safely.",
        aliases=("move-closure", "thread-spawn", "static-lifetime"),
    ),
    GotchaInfo(
        key="float-ord",
        title="Floats are not `Ord` or `Eq`",
        summary="`f64` has NaN, so it can't be sorted with `sort()` or used as a HashMap key.",
        bad="""let mut v = vec![2.5, 1.0];
v.sort(); // error[E0277]: the trait bound `f64: Ord` is not satisfied""",
        good="""v.sort_by(|a, b| a.total_cmp(b));
let max = v.iter().copied().fold(f64::MIN, f64::max);""",
        why="NaN != NaN, so floats only implement `PartialOrd` and `PartialEq`. Use `total_cmp`, or wrap the value in an ordered type such as `ordered_float::OrderedFloat`.",
        aliases=("float", "nan", "f64-sort", "partial-ord"),
    ),
    GotchaInfo(
        key="string-vs-str",
        title="`&String` parameters instead of `&str`",
        summary="Accept `&str` so callers can pass literals, `&String` and slices.",
        bad="""fn greet(name: &String) {}
greet("bob"); // error[E0308]: expected `&String`, found `&str`""",
        good="""fn greet(name: &str) {}
greet("bob");
greet(&String::from("bob")); // &String coerces to &str""",
        why="`&String` derefs to `&str`, but not the other way round. The same applies to `&Vec<T>` versus `&[T]` and `&PathBuf` versus `&Path`.",
        aliases=("str", "string", "deref-coercion", "slice-params"),
    ),
)


IDIOMS_DB: tuple[IdiomInfo, ...] = (
    IdiomInfo(
        key="read-file",
        title="Read a file",
        summary="Whole file into a String, or line by line without loading it all.",
        example="""use std::{fs, fs::File, io::{BufRead, BufReader}};

let text = fs::read_to_string("config.toml")?;
for line in BufReader::new(File::open("big.log")?).lines() {
    let line = line?;
}""",
        aliases=("file", "read", "io"),
    ),
    IdiomInfo(
        key="error-handling",
        title="Error handling with `?`",
        summary="Propagate errors with `?`; pick the error type by crate role.",
        example="""use std::error::Error;

fn run() -> Result<(), Box<dyn Error>> {
    let n: i32 = "42".parse()?; // ParseIntError -> Box<dyn Error>
    Ok(())
}""",
        notes="Libraries: define enums with `thiserror`. Applications: `anyhow::Result` adds context via `.context(...)`.",
        aliases=("errors", "result", "question-mark", "anyhow", "thiserror"),
    ),
    IdiomInfo(
        key="option-combinators",
        title="Option and Result combinators",
        summary="Transform values without nested `match`.",
        example="""let len = name.as_deref().map(str::len).unwrap_or(0);
let port = env.get("PORT").and_then(|p| p.parse::<u16>().ok()).unwrap_or(8080);
let user = maybe_user.ok_or(Error::NotLoggedIn)?;""",
        aliases=("option", "combinators", "map", "and-then"),
    ),
    IdiomInfo(
        key="collect-result",
        title="Collect into `Result` or `Option`",
        summary="Turn an iterator of `Result<T, E>` into `Result<Vec<T>, E>`, stopping at the first error.",
        example="""let nums: Result<Vec<i32>, _> = ["1", "2", "x"].iter().map(|s| s.parse::<i32>()).collect();
// Err(ParseIntError) because of "x"; Option<Vec<_>> works the same way""",
        aliases=("collect", "try-collect", "transpose"),
    ),
    IdiomInfo(
        key="entry-api",
        title="Counting and grouping with the entry API",
        summary="Look up and insert in one hash, without `contains_key` then `insert`.",
        example="""use std::collections::HashMap;

let mut counts: HashMap<&str, usize> = HashMap::new();
for word in text.split_whitespace() {
    *counts.entry(word).or_default() += 1;
}
let mut groups: HashMap<usize, Vec<&str>> = HashMap::new();
for w in words { groups.entry(w.len()).or_default().push(w); }""",
        aliases=("group-by", "count", "hashmap", "word-count"),
    ),
    IdiomInfo(
        key="builder",
        title="Builder pattern",
        summary="Chain setters that take and return `self`; start from `Default`.",
        example="""#[derive(Default)]
struct Config { port: u16, verbose: bool }

impl Config {
    fn port(mut self, port: u16) -> Self { self.port = port; self }
    fn verbose(mut self, on: bool) -> Self { self.verbose = on; self }
}
let cfg = Config::default().port(8080).verbose(true);""",
        aliases=("builders", "fluent"),
    ),
    IdiomInfo(
        key="newtype",
        title="Newtype pattern",
        summary="Wrap a primitive in a tuple struct so the compiler keeps IDs and units apart.",
        example="""struct UserId(u64);
struct OrderId(u64);

fn load(id: UserId) {}
// load(OrderId(1)); // does not compile""",
        aliases=("wrapper", "typed-id"),
    ),
    IdiomInfo(
        key="let-else",
        title="`let ... else` for early exits",
        summary="Destructure or bail out, keeping the happy path unindented.",
        example="""let Some(user) = users.get(&id) else {
    return Err(Error::NotFound);
};""",
        since="1.65",
        aliases=("early-return", "guard"),
    ),
    IdiomInfo(
        key="matches",
        title="`matches!` for boolean pattern tests",
        summary="Test a pattern (with optional guard) as an expression.",
        example="""let is_letter = matches!(c, 'a'..='z' | 'A'..='Z');
assert!(matches!(result, Err(Error::Timeout { .. })));""",
        since="1.42",
        aliases=("pattern", "matches-macro"),
    ),
    IdiomInfo(
        key="from-impl",
        title="`From` impls make `?` convert errors",
        summary="Implement `From<Source>` for your error type and `?` does the wrapping.",
        example="""impl From<std::io::Error> for MyError {
    fn from(e: std::io::Error) -> Self { MyError::Io(e) }
}
fn read() -> Result<String, MyError> {
    Ok(std::fs::read_to_string("x")?) // io::Error -> MyError
}""",
        aliases=("from", "into", "conversion"),
    ),
    IdiomInfo(
        key="mem-take",
        title="`mem::take` and `mem::replace`",
        summary="Move a value out of `&mut` by leaving a replacement behind.",
        example="""let old = std::mem::take(&mut self.buffer);             // leaves Default::default()
let prev = std::mem::replace(&mut self.state, State::Done);""",
        aliases=("mem-replace", "take", "swap"),
    ),
    IdiomInfo(
        key="dedupe",
        title="Remove duplicates",
        summary="Sorted dedup, or an order-preserving retain.",
        example="""v.sort_unstable();
v.dedup();                                   // sorted, unique

let mut seen = std::collections::HashSet::new();
v.retain(|x| seen.insert(*x));               // keeps first occurrences, original order""",
        aliases=("unique", "dedup", "distinct"),
    ),
    IdiomInfo(
        key="iterator-chains",
        title="Iterator chains",
        summary="`zip`, `enumerate`, `windows` and `chunks` replace index loops.",
        example="""for (i, (a, b)) in xs.iter().zip(&ys).enumerate() {}
let diffs: Vec<_> = xs.windows(2).map(|w| w[1] - w[0]).collect();
for chunk in xs.chunks(3) {}""",
        aliases=("iter", "zip", "enumerate", "loops"),
    ),
    IdiomInfo(
        key="struct-update",
        title="Struct update syntax",
        summary="Override a few fields and take the rest from `Default`.",
        example="""let opts = Options { verbose: true, ..Default::default() };""",
        aliases=("default", "update", "defaults"),
    ),
)

SYNTAX_DB: tuple[SyntaxInfo, ...] = (
    SyntaxInfo(
        key="question-mark",
        symbol="?",
        title="Try operator",
        category="Error handling",
        summary="Unwraps `Ok` / `Some`, or returns early with the `Err` / `None` (converting the error through `From`).",
        example="""fn port(s: &str) -> Result<u16, std::num::ParseIntError> {
    let n = s.trim().parse::<u16>()?; // returns early on Err
    Ok(n)
}""",
        doc="reference/expressions/operator-expr.html#the-question-mark-operator",
        aliases=("try", "question", "propagate"),
    ),
    SyntaxInfo(
        key="borrow",
        symbol="&",
        title="Borrow (`&` and `&mut`)",
        category="Ownership",
        summary="Creates a shared (`&`) or exclusive (`&mut`) reference without taking ownership.",
        example="""let mut s = String::from("hi");
let r1 = &s;          // any number of shared borrows...
let r2 = &s;
println!("{r1} {r2}");
let m = &mut s;       // ...or exactly one exclusive borrow
m.push('!');""",
        doc="reference/expressions/operator-expr.html#borrow-operators",
        aliases=("&mut", "ref", "reference", "borrowing", "ampersand"),
    ),
    SyntaxInfo(
        key="deref",
        symbol="*",
        title="Dereference",
        category="Ownership",
        summary="Follows a reference or smart pointer to the value; also used to assign through `&mut`.",
        example="""let mut n = 5;
let r = &mut n;
*r += 1;
let boxed = Box::new(10);
assert_eq!(*boxed, 10);""",
        doc="reference/expressions/operator-expr.html#the-dereference-operator",
        aliases=("deref", "dereference", "asterisk"),
    ),
    SyntaxInfo(
        key="range",
        symbol="..",
        title="Ranges, struct update and rest patterns",
        category="Expressions",
        summary="`a..b` is half-open, `a..=b` inclusive. `..` also means 'the rest' in patterns and struct update.",
        example="""for i in 0..3 {}                  // 0, 1, 2
for i in 0..=3 {}                 // 0, 1, 2, 3
let tail = &v[2..];
let p = Point { x: 1, ..base };   // struct update
let [first, ..] = arr;            // rest pattern""",
        doc="reference/expressions/range-expr.html",
        aliases=("..=", "range", "dotdot", "inclusive-range", "rest", "spread"),
    ),
    SyntaxInfo(
        key="path",
        symbol="::",
        title="Path separator",
        category="Paths",
        summary="Separates module, type and item names: `std::mem::swap`, `Vec::new`, `<T as Trait>::method`.",
        example="""use std::collections::HashMap;
let v = Vec::<i32>::with_capacity(8);
let n = <i32 as std::str::FromStr>::from_str("5");""",
        doc="reference/paths.html",
        aliases=("path", "namespace", "double-colon", "scope"),
    ),
    SyntaxInfo(
        key="turbofish",
        symbol="::<>",
        title="Turbofish",
        category="Generics",
        summary="Supplies generic arguments in expression position when inference needs help.",
        example="""let n = "5".parse::<u8>()?;
let v = (0..4).collect::<Vec<_>>();""",
        doc="reference/paths.html#paths-in-expressions",
        aliases=("turbofish", "generic-args", "::<"),
    ),
    SyntaxInfo(
        key="arrow",
        symbol="->",
        title="Return type arrow",
        category="Functions",
        summary="Declares the return type of a function or closure.",
        example="""fn add(a: i32, b: i32) -> i32 { a + b }
let f = |x: i32| -> i32 { x * 2 };""",
        doc="reference/items/functions.html",
        aliases=("return-type", "thin-arrow"),
    ),
    SyntaxInfo(
        key="fat-arrow",
        symbol="=>",
        title="Match arm arrow",
        category="Pattern matching",
        summary="Separates a pattern from the expression run when it matches.",
        example="""let label = match n {
    0 => "zero",
    1..=9 => "small",
    _ => "big",
};""",
        doc="reference/expressions/match-expr.html",
        aliases=("match", "fat", "match-arm"),
    ),
    SyntaxInfo(
        key="closure",
        symbol="|x|",
        title="Closure",
        category="Functions",
        summary="Anonymous function that can capture its environment; `move` forces capture by value.",
        example="""let add = |a, b| a + b;
let name = String::from("x");
let own = move || println!("{name}");""",
        doc="reference/expressions/closure-expr.html",
        aliases=("closure", "lambda", "||", "move", "pipes"),
    ),
    SyntaxInfo(
        key="lifetime",
        symbol="'a",
        title="Lifetime annotation",
        category="Ownership",
        summary="Names how long a reference is valid so the compiler can relate input and output borrows. `'static` lives for the whole program; `'_` asks to infer.",
        example="""fn longest<'a>(a: &'a str, b: &'a str) -> &'a str {
    if a.len() > b.len() { a } else { b }
}
struct Parser<'src> { input: &'src str }""",
        doc="book/ch10-03-lifetime-syntax.html",
        aliases=("lifetime", "'static", "'_", "lifetimes", "tick"),
    ),
    SyntaxInfo(
        key="bang",
        symbol="!",
        title="Macro call / never type",
        category="Macros and types",
        summary="`name!(..)` invokes a macro. As a type, `!` is the never type of expressions that don't return.",
        example="""println!("hi");
fn fail() -> ! { panic!("boom") }
let n: u32 = match s.parse() { Ok(n) => n, Err(_) => fail() };""",
        doc="reference/types/never.html",
        aliases=("never", "macro", "macro-bang", "not"),
    ),
    SyntaxInfo(
        key="underscore",
        symbol="_",
        title="Wildcard / ignored value",
        category="Pattern matching",
        summary="Matches anything without binding; also an inferred type (`Vec<_>`) and an unused-variable marker (`_x`).",
        example="""match pair { (0, _) => {}, (_, y) => {} }
let _ = fallible();           // dropped immediately
let v: Vec<_> = it.collect(); // infer the element type""",
        doc="reference/patterns.html#wildcard-pattern",
        aliases=("underscore", "wildcard", "ignore", "infer"),
    ),
    SyntaxInfo(
        key="at-binding",
        symbol="@",
        title="Binding pattern",
        category="Pattern matching",
        summary="Binds a name to a value while also testing it against a sub-pattern.",
        example="""match age {
    n @ 13..=19 => println!("teen: {n}"),
    n => println!("other: {n}"),
}""",
        doc="reference/patterns.html#identifier-patterns",
        aliases=("at", "bind", "binding"),
    ),
    SyntaxInfo(
        key="as-cast",
        symbol="as",
        title="Primitive cast",
        category="Expressions",
        summary="Converts between primitive types. Narrowing casts truncate and float to int saturates, so prefer `From` / `TryFrom` when you can.",
        example="""let a = 300_i32 as u8;        // 44 (truncates)
let b = -1.5_f64 as u32;      // 0 (saturates)
let c = u8::try_from(300_i32); // Err(..)""",
        doc="reference/expressions/operator-expr.html#type-cast-expressions",
        aliases=("as", "cast", "casting"),
    ),
    SyntaxInfo(
        key="attribute",
        symbol="#[]",
        title="Attribute",
        category="Items",
        summary="Metadata on an item. `#[..]` applies to the next item, `#![..]` to the enclosing one.",
        example="""#![forbid(unsafe_code)]

#[derive(Debug, Clone, PartialEq)]
struct P { x: i32 }

#[cfg(test)]
mod tests {}""",
        doc="reference/attributes.html",
        aliases=("attribute", "derive", "#![]", "#", "cfg", "attr"),
    ),
    SyntaxInfo(
        key="raw-identifier",
        symbol="r#",
        title="Raw identifier / raw string",
        category="Lexical",
        summary='`r#name` lets you use a keyword as an identifier; `r".."` and `r#".."#` are raw strings with no escapes.',
        example="""let r#type = 5;
let path = r"C:\\temp\\file";
let json = r#"{"k": "v"}"#;""",
        doc="reference/identifiers.html#raw-identifiers",
        aliases=("raw", "raw-string", "raw-ident"),
    ),
    SyntaxInfo(
        key="maybe-sized",
        symbol="?Sized",
        title="Relaxed `Sized` bound",
        category="Generics",
        summary="Generic parameters are `Sized` by default; `?Sized` opts out so `str`, `[T]` and `dyn Trait` are allowed.",
        example="""fn print_it<T: ?Sized + std::fmt::Debug>(v: &T) { println!("{v:?}"); }
print_it("a str");
print_it(&[1, 2, 3][..]);""",
        doc="std/marker/trait.Sized.html",
        aliases=("sized", "?sized", "dst"),
    ),
    SyntaxInfo(
        key="generics",
        symbol="<T>",
        title="Generic parameters",
        category="Generics",
        summary="Declares type, lifetime and const parameters; bounds go inline or in a `where` clause.",
        example="""fn largest<T: PartialOrd + Copy>(xs: &[T]) -> T { xs[0] }
struct Buf<const N: usize> { data: [u8; N] }
impl<T> Stack<T> where T: Clone {}""",
        doc="reference/items/generics.html",
        aliases=(
            "generic",
            "generics",
            "type-param",
            "const-generics",
            "where",
        ),
    ),
)

COMPLEXITY_DB: tuple[ComplexityInfo, ...] = (
    ComplexityInfo(
        key="vec",
        title="Vec<T>",
        category="Sequence",
        summary="Contiguous growable array and the default collection.",
        rows=(
            ("Index `v[i]`", "O(1)"),
            ("`push`", "O(1) amortized"),
            ("`pop`", "O(1)"),
            ("`insert(i, x)` / `remove(i)`", "O(n)"),
            ("`swap_remove(i)`", "O(1)"),
            ("`contains` / `iter().position`", "O(n)"),
            ("`extend` (k items)", "O(k) amortized"),
            ("`sort` / `sort_unstable`", "O(n log n)"),
            ("`binary_search` (sorted)", "O(log n)"),
        ),
        notes=(
            "Growth doubles capacity, so `push` is amortized O(1) but a reallocation copies everything.",
            "`Vec::with_capacity(n)` avoids reallocations when the size is known.",
            "`swap_remove` is O(1) because it moves the last element into the hole (order not kept).",
        ),
        example="""let mut v = Vec::with_capacity(1000);
v.extend(0..1000);
v.swap_remove(3);""",
        aliases=("vector", "array-list", "arraylist", "list"),
    ),
    ComplexityInfo(
        key="vecdeque",
        title="VecDeque<T>",
        category="Sequence",
        summary="Growable ring buffer with O(1) operations at both ends.",
        rows=(
            ("Index `d[i]`", "O(1)"),
            ("`push_back` / `push_front`", "O(1) amortized"),
            ("`pop_back` / `pop_front`", "O(1)"),
            ("`insert(i, x)` / `remove(i)`", "O(min(i, n - i))"),
            ("`contains`", "O(n)"),
            ("`make_contiguous`", "O(n)"),
        ),
        notes=(
            "Use it as a queue or deque. A `Vec` makes `remove(0)` O(n).",
            "Elements may wrap around the buffer, so `as_slices` can return two slices.",
        ),
        example="""let mut q = std::collections::VecDeque::new();
q.push_back(1);
q.push_front(0);
let next = q.pop_front();""",
        aliases=("deque", "queue", "ring-buffer", "vec-deque"),
    ),
    ComplexityInfo(
        key="hashmap",
        title="HashMap<K, V> / HashSet<T>",
        category="Hash table",
        summary="SwissTable-based hash map; SipHash 1-3 by default for DoS resistance.",
        rows=(
            ("`insert`", "O(1) average"),
            ("`get` / `contains_key`", "O(1) average"),
            ("`remove`", "O(1) average"),
            ("`entry`", "O(1) average"),
            ("Iteration", "O(capacity)"),
            ("Resize / rehash", "O(n)"),
            ("Worst case (collisions)", "O(n)"),
        ),
        notes=(
            "Iteration order is unspecified and differs between runs. Use `BTreeMap` or `indexmap` for ordering.",
            "The default hasher favours safety; `FxHashMap` / `ahash` are faster for trusted keys.",
            "Keys must implement `Eq + Hash`, so `f32` and `f64` cannot be keys.",
        ),
        example="""use std::collections::{HashMap, HashSet};
let mut m = HashMap::new();
m.insert("a", 1);
let seen: HashSet<_> = [1, 2, 2].into_iter().collect();""",
        aliases=("hashset", "hash", "map", "dict", "set", "hash-map"),
    ),
    ComplexityInfo(
        key="btreemap",
        title="BTreeMap<K, V> / BTreeSet<T>",
        category="Ordered tree",
        summary="B-tree keeping keys sorted; cache-friendlier than a binary tree.",
        rows=(
            ("`insert` / `get` / `remove`", "O(log n)"),
            ("`first_key_value` / `last_key_value`", "O(log n)"),
            ("`range(a..b)`", "O(log n + k)"),
            ("Iteration (sorted)", "O(n)"),
            ("`append` (merge)", "O(n + m)"),
        ),
        notes=(
            "Keys need only `Ord`, no `Hash`.",
            "Pick it when you need sorted iteration, range queries or min/max.",
        ),
        example="""use std::collections::BTreeMap;
let mut m = BTreeMap::new();
m.insert(3, "c"); m.insert(1, "a");
for (k, v) in m.range(2..) {}""",
        aliases=("btreeset", "btree", "ordered-map", "sorted-map", "bst"),
    ),
    ComplexityInfo(
        key="binaryheap",
        title="BinaryHeap<T>",
        category="Priority queue",
        summary="Max-heap on top of a `Vec`.",
        rows=(
            ("`push`", "O(1) average, O(log n) worst"),
            ("`pop`", "O(log n)"),
            ("`peek`", "O(1)"),
            ("`BinaryHeap::from(vec)`", "O(n)"),
            ("`into_sorted_vec`", "O(n log n)"),
        ),
        notes=(
            "It is a max-heap. Wrap items in `std::cmp::Reverse` for a min-heap.",
            "There is no decrease-key, so Dijkstra implementations push duplicates and skip stale entries.",
        ),
        example="""use std::{cmp::Reverse, collections::BinaryHeap};
let mut h = BinaryHeap::new();
h.push(Reverse((5, "task")));
let next = h.pop();""",
        aliases=("heap", "priority-queue", "pq", "binary-heap"),
    ),
    ComplexityInfo(
        key="linkedlist",
        title="LinkedList<T>",
        category="Sequence",
        summary="Doubly linked list. Rarely the right choice in Rust.",
        rows=(
            ("`push_front` / `push_back`", "O(1)"),
            ("`pop_front` / `pop_back`", "O(1)"),
            ("`append`", "O(1)"),
            ("`split_off(i)`", "O(min(i, n - i))"),
            ("`contains`", "O(n)"),
            ("Index access", "not supported"),
        ),
        notes=(
            "Poor cache locality: `Vec` and `VecDeque` are usually faster even for insert-heavy workloads.",
            "The std docs themselves recommend `Vec` or `VecDeque` in most cases.",
        ),
        example="""use std::collections::LinkedList;
let mut l = LinkedList::new();
l.push_back(1);
l.push_front(0);""",
        aliases=("list", "linked-list", "ll"),
    ),
    ComplexityInfo(
        key="string",
        title="String / &str",
        category="Text",
        summary="UTF-8 encoded; operations are measured in bytes, not characters.",
        rows=(
            ("`len`", "O(1) (bytes)"),
            ("`push` / `push_str`", "O(1) amortized / O(k)"),
            ("`&s[a..b]`", "O(1) (char-boundary check)"),
            ("`chars().nth(i)`", "O(i)"),
            ("`chars().count()`", "O(n)"),
            ("`contains` / `find`", "O(n + m) (Two-Way)"),
            ("`to_lowercase` / `replace`", "O(n)"),
        ),
        notes=(
            "There is no O(1) 'i-th character' because characters have variable width.",
            "Use `String::with_capacity` when building large strings, and `format!` / `write!` over repeated `+`.",
        ),
        example="""let mut s = String::with_capacity(64);
s.push_str("héllo");
assert_eq!(s.len(), 6);            // bytes
assert_eq!(s.chars().count(), 5);  // chars""",
        aliases=("str", "text", "strings"),
    ),
    ComplexityInfo(
        key="sorting",
        title="Slice sorting",
        category="Algorithm",
        summary="`sort` is stable (driftsort), `sort_unstable` is faster and in place (ipnsort).",
        rows=(
            ("`sort` / `sort_by_key`", "O(n log n), O(n) extra space"),
            ("`sort_unstable`", "O(n log n), O(log n) extra space"),
            ("Already sorted input", "O(n)"),
            ("`select_nth_unstable`", "O(n) average"),
            ("`binary_search`", "O(log n)"),
            ("`sort_by_cached_key`", "O(n log n) + O(n) key calls"),
        ),
        notes=(
            "Since Rust 1.81 both sorts panic on inconsistent `Ord` implementations rather than silently misbehaving.",
            "Prefer `sort_unstable` unless equal elements must keep their relative order.",
        ),
        example="""v.sort_unstable();
people.sort_by_key(|p| p.age);
let idx = v.binary_search(&target);""",
        aliases=(
            "sort",
            "sort-unstable",
            "timsort",
            "driftsort",
            "slice-sort",
            "alg",
        ),
    ),
)


EDITIONS_DB: tuple[EditionInfo, ...] = (
    EditionInfo(
        key="2015",
        title="Rust 2015",
        since="1.0",
        released="2015-05-15",
        summary="The original edition. `rustc` still defaults to it when no `--edition` is given.",
        highlights=(
            "`extern crate` is required to use dependencies",
            "`use` paths are relative to the crate root",
            "`async`, `await` and `dyn` are ordinary identifiers",
            "Anonymous trait method parameters (`fn f(u8);`) are accepted",
        ),
        aliases=("rust-2015", "edition-2015", "ed2015"),
    ),
    EditionInfo(
        key="2018",
        title="Rust 2018",
        since="1.31",
        released="2018-12-06",
        summary="The productivity edition: simpler modules, NLL and async groundwork.",
        highlights=(
            "Non-lexical lifetimes make the borrow checker far less strict about scope",
            "Simplified paths: `crate::`, no `extern crate`, uniform `use` paths",
            "`async`, `await`, `dyn` and `try` become keywords",
            "Raw identifiers (`r#try`)",
            "Anonymous trait parameters removed",
        ),
        aliases=("rust-2018", "edition-2018", "ed2018"),
    ),
    EditionInfo(
        key="2021",
        title="Rust 2021",
        since="1.56",
        released="2021-10-21",
        summary="Small, mostly ergonomic changes.",
        highlights=(
            "Closures capture disjoint fields instead of whole structs",
            "`IntoIterator` for arrays: `for x in [1, 2, 3]` yields values",
            "`TryFrom`, `TryInto` and `FromIterator` join the prelude",
            "Or-patterns inside `macro_rules!` `$p:pat`",
            "`panic!` always takes a format string; reserved `prefix#ident` syntax",
            "Cargo feature resolver 2 is the default",
        ),
        aliases=("rust-2021", "edition-2021", "ed2021"),
    ),
    EditionInfo(
        key="2024",
        title="Rust 2024",
        since="1.85",
        released="2025-02-20",
        summary="The largest edition so far, focused on soundness and drop-order consistency.",
        highlights=(
            "`impl Trait` return types capture all in-scope generics and lifetimes by default",
            "`if let` temporaries drop before the `else` block; tail-expression temporaries drop before locals",
            "`extern` blocks must be `unsafe extern`; `unsafe_op_in_unsafe_fn` warns",
            "`#[no_mangle]`, `#[export_name]` and `#[link_section]` become `#[unsafe(...)]`",
            "References to `static mut` are denied by default",
            "`gen` is reserved; never-type fallback changed",
            "`Box<[T]>` iterates by value; `Future` and `IntoFuture` join the prelude",
            "Cargo resolver 3 is MSRV-aware; rustfmt gets a 2024 style edition",
        ),
        aliases=("rust-2024", "edition-2024", "ed2024", "latest", "newest"),
    ),
)
