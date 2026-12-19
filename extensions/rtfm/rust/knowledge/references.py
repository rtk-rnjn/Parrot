# extensions/rtfm/rust/knowledge/references.py

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class RustTip:
    key: str
    title: str
    summary: str
    bad: str
    good: str
    url: str
    aliases: tuple[str, ...] = ()


GOTCHAS: tuple[RustTip, ...] = (
    RustTip(
        "string-vs-str",
        "String vs &str",
        "`String` owns a growable UTF-8 buffer. `&str` borrows a UTF-8 slice. Accept `&str` for read-only text and return `String` when creating owned text.",
        'fn greet(name: &String) { println!("hi {name}"); }',
        'fn greet(name: &str) { println!("hi {name}"); }\n\nlet owned = String::from("Ada");\ngreet(&owned);\ngreet("Grace");',
        "https://doc.rust-lang.org/book/ch08-02-strings.html",
        ("str", "string", "owned string", "borrowed string", "string slice"),
    ),
    RustTip(
        "unwrap",
        "Avoid unwrap in recoverable paths",
        "`unwrap` panics when an `Option` is `None` or a `Result` is `Err`. Propagate expected failures with `?`, or handle them with `match` / `if let`.",
        'let config = std::fs::read_to_string("app.toml").unwrap();',
        'let config = std::fs::read_to_string("app.toml")?;',
        "https://doc.rust-lang.org/book/ch09-02-recoverable-errors-with-result.html",
        ("panic", "expect", "result", "option"),
    ),
    RustTip(
        "indexing",
        "Indexing can panic",
        "Index syntax checks bounds at runtime and panics for an invalid index. Use `.get()` when the index may be out of range.",
        "let value = items[index];",
        'if let Some(value) = items.get(index) {\n    println!("{value}");\n}',
        "https://doc.rust-lang.org/std/primitive.slice.html#method.get",
        ("bounds", "out of bounds", "slice index"),
    ),
    RustTip(
        "hashmap-order",
        "HashMap iteration order is unspecified",
        "A `HashMap` does not promise a stable iteration order. Sort keys or use `BTreeMap` when output order matters.",
        'for (key, value) in &map { println!("{key}: {value}"); }',
        'let mut keys: Vec<_> = map.keys().collect();\nkeys.sort();\nfor key in keys { println!("{key}: {}", map[key]); }',
        "https://doc.rust-lang.org/std/collections/struct.HashMap.html",
        ("hashmap", "iteration order", "deterministic order", "sorted map"),
    ),
    RustTip(
        "vec-remove",
        "Removing from the middle of a Vec shifts elements",
        "`Vec::remove(index)` is O(n) because later elements move left. Use `swap_remove` when order does not matter, or a deque/list when the access pattern needs it.",
        "queue.remove(0); // shifts every remaining element",
        "queue.swap_remove(0); // O(1), but changes order\n// For a FIFO queue, use VecDeque::pop_front().",
        "https://doc.rust-lang.org/std/vec/struct.Vec.html#method.remove",
        ("remove", "complexity", "performance", "front of vec"),
    ),
    RustTip(
        "copy-clone",
        "Copy and Clone mean different costs",
        "`Copy` is an implicit bitwise duplication for small value types. `Clone` is explicit and may allocate or do other work, so cloning a `String` copies its buffer.",
        "let second = text; // moves String; text can no longer be used",
        "let second = text.clone(); // explicit allocation and copy\nlet view: &str = &text; // borrow without copying",
        "https://doc.rust-lang.org/std/marker/trait.Copy.html",
        ("move", "clone", "copy", "ownership"),
    ),
    RustTip(
        "mutable-aliases",
        "A mutable borrow must be exclusive",
        "While `&mut T` exists, Rust prevents other reads or writes through aliases. Keep mutable borrows short, or use interior-mutability types when shared mutation is required.",
        "let first = &mut value;\nlet second = &mut value;",
        "let first = &mut value;\n*first += 1;\nlet second = &mut value;\n*second += 1;",
        "https://doc.rust-lang.org/book/ch04-02-references-and-borrowing.html",
        ("borrow checker", "aliasing", "mutable reference", "borrow"),
    ),
    RustTip(
        "async-executor",
        "An async block does not run by itself",
        "Calling an `async fn` creates a future. The future only makes progress when an executor polls it, usually through `.await` inside a running async task.",
        "let response = fetch_data(); // this is a Future, not the response",
        "let response = fetch_data().await?;",
        "https://doc.rust-lang.org/book/ch17-01-futures-and-syntax.html",
        ("future", "await", "executor", "async function"),
    ),
)


IDIOMS: tuple[RustTip, ...] = (
    RustTip(
        "propagate-errors",
        "Propagate errors with ?",
        "Use `?` when the caller can decide what to do with a failure.",
        "match read(path) { Ok(value) => value, Err(error) => return Err(error.into()), }",
        "let value = read(path)?;",
        "https://doc.rust-lang.org/book/ch09-02-recoverable-errors-with-result.html",
        ("?", "result", "error propagation"),
    ),
    RustTip(
        "entry-api",
        "Use the map Entry API for insert-or-update",
        "`entry` performs the lookup once and gives an occupied or vacant entry to update in place.",
        "if !counts.contains_key(word) { counts.insert(word, 0); }\n*counts.get_mut(word).unwrap() += 1;",
        "*counts.entry(word).or_insert(0) += 1;",
        "https://doc.rust-lang.org/std/collections/struct.HashMap.html#method.entry",
        ("hashmap", "map", "count frequencies"),
    ),
    RustTip(
        "accept-slices",
        "Accept slices instead of owned containers",
        "A `&[T]` parameter accepts arrays, vectors, and other slices without transferring ownership.",
        "fn sum(values: &Vec<i32>) -> i32 { values.iter().sum() }",
        "fn sum(values: &[i32]) -> i32 { values.iter().sum() }",
        "https://doc.rust-lang.org/book/ch04-03-slices.html",
        ("vec parameter", "borrow", "slice"),
    ),
    RustTip(
        "iterators",
        "Compose lazy iterators, then collect once",
        "Iterator adapters are lazy. Chain transformations and collect into the destination once instead of allocating temporary vectors.",
        "let doubled: Vec<_> = values.iter().map(|n| n * 2).collect();\nlet kept: Vec<_> = doubled.into_iter().filter(|n| *n > 0).collect();",
        "let kept: Vec<_> = values.iter().map(|n| n * 2).filter(|n| *n > 0).collect();",
        "https://doc.rust-lang.org/book/ch13-02-iterators.html",
        ("iterator", "map", "filter", "collect"),
    ),
    RustTip(
        "newtype",
        "Use a newtype to make values distinct",
        "A tuple struct creates a distinct type with no runtime overhead, preventing values with the same primitive representation from being mixed.",
        "fn transfer(from: u64, to: u64, cents: u64) { /* easy to swap args */ }",
        "struct AccountId(u64);\nstruct Cents(u64);\nfn transfer(from: AccountId, to: AccountId, amount: Cents) {}",
        "https://doc.rust-lang.org/book/ch20-03-advanced-types.html#using-the-newtype-pattern-for-type-safety-and-abstraction",
        ("type safety", "units", "tuple struct"),
    ),
    RustTip(
        "cow",
        "Use Cow when a value is usually borrowed",
        "`Cow<'a, T>` can borrow a value and allocate an owned value only when a transformation requires it.",
        "fn trim(input: &str) -> String { input.trim().to_owned() }",
        "use std::borrow::Cow;\nfn trim(input: &str) -> Cow<'_, str> {\n    if input.trim() == input { Cow::Borrowed(input) } else { Cow::Owned(input.trim().to_owned()) }\n}",
        "https://doc.rust-lang.org/std/borrow/enum.Cow.html",
        ("copy on write", "borrowed or owned", "allocation"),
    ),
)


@dataclass(frozen=True, slots=True)
class RustReference:
    key: str
    title: str
    summary: str
    example: str
    url: str
    aliases: tuple[str, ...] = ()


SYNTAX: tuple[RustReference, ...] = (
    RustReference(
        "?",
        "Question mark operator",
        "Propagates `Err` or `None` from a function that returns a compatible `Result` or `Option`.",
        'fn read() -> Result<String, std::io::Error> {\n    Ok(std::fs::read_to_string("a.txt")?)\n}',
        "https://doc.rust-lang.org/reference/expressions/operator-expr.html#the-question-mark-operator",
        ("try", "error propagation"),
    ),
    RustReference(
        "::",
        "Path separator",
        "Separates modules, associated items, and generic type paths.",
        "use std::collections::HashMap;\nlet map = HashMap::<String, usize>::new();",
        "https://doc.rust-lang.org/reference/paths.html",
        ("path", "namespace"),
    ),
    RustReference(
        "->",
        "Return type arrow",
        "Separates function parameters from the return type, and appears in closure return annotations.",
        "fn size(value: &str) -> usize { value.len() }",
        "https://doc.rust-lang.org/reference/items/functions.html",
        ("return type", "arrow"),
    ),
    RustReference(
        "=>",
        "Match arm separator",
        "Separates a pattern from the expression that arm evaluates.",
        "match result {\n    Ok(value) => value,\n    Err(_) => 0,\n}",
        "https://doc.rust-lang.org/reference/expressions/match-expr.html",
        ("match", "fat arrow"),
    ),
    RustReference(
        "..",
        "Range and struct update syntax",
        "Creates an exclusive range (`start..end`) or fills remaining struct fields from another value (`..base`).",
        'for n in 0..3 { println!("{n}"); }\nlet next = Point { x: 4, ..point };',
        "https://doc.rust-lang.org/reference/expressions/range-expr.html",
        ("range", "struct update"),
    ),
    RustReference(
        "..=",
        "Inclusive range",
        "Includes both endpoints; commonly used in range patterns and loops.",
        'for n in 1..=3 { println!("{n}"); }',
        "https://doc.rust-lang.org/reference/expressions/range-expr.html",
        ("inclusive range", "range"),
    ),
    RustReference(
        "'",
        "Lifetime and label syntax",
        "A leading apostrophe introduces a lifetime or a loop label; character literals use paired apostrophes.",
        "fn first<'a>(text: &'a str) -> &'a str { text }\n'outer: loop { break 'outer; }",
        "https://doc.rust-lang.org/reference/lifetime-elision.html",
        ("lifetime", "loop label", "apostrophe"),
    ),
    RustReference(
        "&",
        "Borrow and reference operator",
        "Creates a shared reference; `&mut` creates an exclusive mutable reference. In patterns, it can match through a reference.",
        'let value = String::from("Rust");\nlet borrowed: &str = &value;',
        "https://doc.rust-lang.org/reference/expressions/operator-expr.html#borrow-operators",
        ("borrow", "reference"),
    ),
    RustReference(
        "*",
        "Dereference operator",
        "Reads or writes through a pointer or reference. Raw pointer dereferences require an unsafe block.",
        "let value = 42;\nlet reference = &value;\nassert_eq!(*reference, 42);",
        "https://doc.rust-lang.org/reference/expressions/operator-expr.html#the-dereference-operator",
        ("dereference", "pointer"),
    ),
    RustReference(
        "!",
        "Macro and never syntax",
        "Follows a macro name at invocation (`println!`) and is also the never type in type position (`!`).",
        'println!("hello");\nfn exit() -> ! { std::process::exit(0) }',
        "https://doc.rust-lang.org/reference/macros.html",
        ("macro", "never type"),
    ),
    RustReference(
        "#[]",
        "Attribute syntax",
        "Applies metadata or compiler behavior to the next item; inner attributes use `#![...]`.",
        "#[derive(Debug, Clone)]\nstruct Point(i32, i32);",
        "https://doc.rust-lang.org/reference/attributes.html",
        ("attribute", "derive", "cfg"),
    ),
    RustReference(
        "dyn",
        "Trait object marker",
        "Marks a dynamically dispatched trait object, usually behind a pointer such as `Box<dyn Trait>`.",
        "fn render(widget: &dyn Widget) { widget.draw(); }",
        "https://doc.rust-lang.org/reference/types/trait-object.html",
        ("trait object", "dynamic dispatch"),
    ),
    RustReference(
        "impl",
        "Implementation and opaque type keyword",
        "Defines inherent or trait implementations, and introduces an opaque `impl Trait` type in selected positions.",
        "impl Display for Point { /* ... */ }\nfn make() -> impl Iterator<Item = u8> { 0..3 }",
        "https://doc.rust-lang.org/reference/items/implementations.html",
        ("implementation", "impl trait"),
    ),
)


EDITION_SUMMARIES: dict[str, tuple[str, str]] = {
    "2015": (
        "The original edition and default for older crates. It uses the pre-2018 module path rules and remains supported.",
        "https://doc.rust-lang.org/edition-guide/rust-2015/index.html",
    ),
    "2018": (
        "Introduced the modern path system, `async`/`.await`, and clearer `dyn Trait` syntax. Existing 2015 crates remain interoperable.",
        "https://doc.rust-lang.org/edition-guide/rust-2018/index.html",
    ),
    "2021": (
        "Refined closure capture, array iteration, prelude imports, and panic behavior. It is a common baseline for libraries.",
        "https://doc.rust-lang.org/edition-guide/rust-2021/index.html",
    ),
    "2024": (
        "The current edition adds more precise RPIT capture rules, requires unsafe qualification for extern blocks and unsafe attributes, and reserves `gen`.",
        "https://doc.rust-lang.org/edition-guide/rust-2024/index.html",
    ),
}


COLLECTION_COMPLEXITY: dict[str, tuple[str, str, str]] = {
    "vec": (
        "Vec<T>",
        "Index and push at the end are O(1) amortized; insert or remove in the middle is O(n).",
        "https://doc.rust-lang.org/std/vec/struct.Vec.html",
    ),
    "vecdeque": (
        "VecDeque<T>",
        "Push and pop at either end are O(1) amortized; indexed access is O(1).",
        "https://doc.rust-lang.org/std/collections/struct.VecDeque.html",
    ),
    "hashmap": (
        "HashMap<K, V>",
        "Lookup, insert, and remove are expected O(1); iteration currently scans capacity, so sparse maps can be slower to walk.",
        "https://doc.rust-lang.org/std/collections/struct.HashMap.html",
    ),
    "hashset": (
        "HashSet<T>",
        "Membership, insert, and remove are expected O(1); iteration scans the table capacity.",
        "https://doc.rust-lang.org/std/collections/struct.HashSet.html",
    ),
    "btreemap": (
        "BTreeMap<K, V>",
        "Lookup, insert, and remove are O(log n); iteration is sorted and efficient in key order.",
        "https://doc.rust-lang.org/std/collections/struct.BTreeMap.html",
    ),
    "btreeset": (
        "BTreeSet<T>",
        "Membership, insert, and remove are O(log n); iteration is sorted.",
        "https://doc.rust-lang.org/std/collections/struct.BTreeSet.html",
    ),
    "binaryheap": (
        "BinaryHeap<T>",
        "Peek is O(1); push and pop are O(log n). It is a max-heap by default.",
        "https://doc.rust-lang.org/std/collections/struct.BinaryHeap.html",
    ),
    "linkedlist": (
        "LinkedList<T>",
        "Known-node insertion and removal are O(1), but locating a node is O(n). Prefer Vec or VecDeque for most workloads due to locality.",
        "https://doc.rust-lang.org/std/collections/struct.LinkedList.html",
    ),
}


__all__ = (
    "COLLECTION_COMPLEXITY",
    "EDITION_SUMMARIES",
    "GOTCHAS",
    "IDIOMS",
    "SYNTAX",
    "RustReference",
    "RustTip",
)
