"""The no-eval literal reader over a bundle's text."""

from __future__ import annotations

import re

import pytest

from ampio_mqtt.logic._jsread import (
    MAX_DEPTH,
    MAX_REFERENCES,
    BundleText,
    EnumRef,
    ReaderError,
)

_ENUMS = (
    'var Me=(e=>(e[e.A=0]="A",e[e.B=5]="B",e[e.NEG=-1]="NEG",e))(Me||{}),'
    'Dk=(e=>(e[e.u8=0]="u8",e[e.bin=1]="bin",e))(Dk||{}),'
    'Ot=(e=>(e[e.u8=7]="u8",e))(Ot||{}),'
    'St=(t=>(t.Trg="trg",t.GetVal="getVal",t))(St||{});'
)


def _reason(reason: str) -> str:
    """A pattern that matches exactly ``reason`` in a ReaderError message."""
    return rf"^{re.escape(reason)} at character \d+$"


def _read(literal: str, prefix: str = _ENUMS) -> object:
    text = prefix + "const Zz=" + literal + ";"
    bundle = BundleText(text)
    value, end = bundle.read_literal(text.index("const Zz=") + len("const Zz="))
    assert text[end] == ";"
    return value


def test_the_collector_reads_numeric_and_string_enums() -> None:
    bundle = BundleText(_ENUMS)
    assert bundle.enums["Me"] == {"A": 0, "B": 5, "NEG": -1}
    assert bundle.enums["St"] == {"Trg": "trg", "GetVal": "getVal"}
    assert set(bundle.enums) == {"Me", "Dk", "Ot", "St"}


def test_the_collector_skips_a_false_start() -> None:
    text = "function f(e){return(e=>(e[e.notAnEnum]))(e)}" + _ENUMS
    assert set(BundleText(text).enums) == {"Me", "Dk", "Ot", "St"}


def test_the_collector_refuses_a_reverse_string_that_is_not_the_name() -> None:
    bundle = BundleText('var Bad=(e=>(e[e.A=0]="B",e))(Bad||{});')
    assert "Bad" not in bundle.enums


def test_the_collector_refuses_two_enums_on_one_variable() -> None:
    text = 'var Me=(e=>(e[e.A=0]="A",e))(Me||{}),Me=(e=>(e[e.B=1]="B",e))(Me||{});'
    with pytest.raises(ReaderError):
        BundleText(text)


def test_an_enum_is_found_by_a_member_only_one_enum_has() -> None:
    bundle = BundleText(_ENUMS)
    assert bundle.enum_with_member("B") == "Me"
    with pytest.raises(ReaderError, match="u8"):
        bundle.enum_with_member("u8")  # Dk and Ot both have it
    with pytest.raises(ReaderError, match="Missing"):
        bundle.enum_with_member("Missing")


@pytest.mark.parametrize(
    ("literal", "expected"),
    [
        ("{a:1,b:[1,2],c:{}}", {"a": 1, "b": [1, 2], "c": {}}),
        ('{"0_0":{uuid:"0_0"}}', {"0_0": {"uuid": "0_0"}}),
        ("{10:{12:3}}", {10: {12: 3}}),
        ("{$q:1,_x:2}", {"$q": 1, "_x": 2}),
        ("[!0,!1,void 0]", [True, False, None]),
        ("[-99,99.9,1e3,.5,2.5e-1,-32768]", [-99, 99.9, 1000, 0.5, 0.25, -32768]),
        ("[1*48,2+3,9-4,1<<4,8|1,1+2*3,(1+2)*3]", [48, 5, 5, 16, 9, 7, 9]),
        ("[256|Me.B,256+Me.B,Me.B*2]", [261, 261, 10]),
        (
            '["\\u2103","a\\"b","\\\\","\\x41","\\n"]',
            ["\u2103", 'a"b', "\\", "A", "\n"],
        ),
        ('"\u2103"', "\u2103"),
        ("[ 1 ,\n 2 ]", [1, 2]),
    ],
)
def test_the_reader_reads_the_literal_subset(literal: str, expected: object) -> None:
    assert _read(literal) == expected


def test_an_enum_member_reads_as_a_reference() -> None:
    assert _read("{t:Dk.u8,o:Ot.u8,n:-Me.B}") == {
        "t": EnumRef(enum="Dk", member="u8", value=0),
        "o": EnumRef(enum="Ot", member="u8", value=7),
        "n": -5,
    }


def test_a_computed_key_takes_the_member_value() -> None:
    assert _read("{[Me.A]:1,[Me.B]:2}") == {0: 1, 5: 2}


def test_a_constant_reference_resolves_once() -> None:
    prefix = _ENUMS + "const Ref={name:Dk.bin},Two=[Ref,Ref];"
    assert _read("{x:Ref,y:Two}", prefix) == {
        "x": {"name": EnumRef("Dk", "bin", 1)},
        "y": [{"name": EnumRef("Dk", "bin", 1)}] * 2,
    }


def test_the_constant_index_records_every_definition_form() -> None:
    text = "var a={},b=[1];const c={k:1};let d=[];x=1,e={};"
    bundle = BundleText(text)
    for name in "abcde":
        assert len(bundle.constant_sites(name)) == 1, name
    assert bundle.constant_sites("x") == ()  # its value is not an object or array
    start = bundle.constant_sites("c")[0]
    assert bundle.constant_at(start + 3) == ("c", start)
    with pytest.raises(ReaderError):
        bundle.constant_at(0)


@pytest.mark.parametrize(
    ("literal", "prefix", "reason"),
    [
        ("{a:f(1)}", _ENUMS, "call of f"),
        ("{a:()=>1}", _ENUMS, "unexpected token ')'"),
        ("{a:function(){}}", _ENUMS, "unsupported word function"),
        ("{...a}", _ENUMS, "unexpected token '.'"),
        ("{a:`x`}", _ENUMS, "unexpected token '`'"),
        ("{a:'x'}", _ENUMS, 'unexpected token "\'"'),
        ("{a:/x/}", _ENUMS, "unexpected token '/'"),
        ("{a:true}", _ENUMS, "unsupported word true"),
        ("{a:null}", _ENUMS, "unsupported word null"),
        ("{a:0x10}", _ENUMS, "unsupported number"),
        ('{a:"\\q"}', _ENUMS, "unsupported escape"),
        ('{a:"open', _ENUMS, "unterminated string"),
        ("{a:1,a:2}", _ENUMS, "repeated key 'a'"),
        ("{a:Nope.X}", _ENUMS, "unresolved enum Nope"),
        ("{a:Me.Nope}", _ENUMS, "unresolved member Me.Nope"),
        ("{a:St.Trg*2}", _ENUMS, "operand of * is not an integer"),
        ("{a:1.5|1}", _ENUMS, "operand of | is not an integer"),
        (
            "{a:Dup}",
            _ENUMS + "var Dup={},q=1;const Dup={};",
            "constant Dup defined 2 times",
        ),
        (
            "{a:Cy1}",
            _ENUMS + "const Cy1={b:Cy2},Cy2={c:Cy1};",
            "reference cycle through Cy1",
        ),
        ("{a:Missing}", _ENUMS, "constant Missing defined 0 times"),
        ("{a:1 /* c */}", _ENUMS, "unexpected token '/'"),
    ],
)
def test_the_reader_refuses_what_is_not_a_literal(
    literal: str, prefix: str, reason: str
) -> None:
    with pytest.raises(ReaderError, match=_reason(reason)):
        _read(literal, prefix)


def test_the_reader_bounds_nesting() -> None:
    assert _read("[" * MAX_DEPTH + "]" * MAX_DEPTH) is not None
    with pytest.raises(ReaderError, match="nesting"):
        _read("[" * (MAX_DEPTH + 1) + "]" * (MAX_DEPTH + 1))


def test_the_reader_bounds_the_reference_chain() -> None:
    names = [f"C{i}" for i in range(MAX_REFERENCES + 2)]
    chain = ",".join(
        f"{name}={{n:{names[i + 1]}}}" for i, name in enumerate(names[:-1])
    )
    prefix = _ENUMS + f"const {chain},{names[-1]}={{}};"
    with pytest.raises(ReaderError, match="reference"):
        _read(f"{{a:{names[0]}}}", prefix)
    short = names[: MAX_REFERENCES - 1]
    chain = ",".join(
        f"{name}={{n:{short[i + 1]}}}" for i, name in enumerate(short[:-1])
    )
    prefix = _ENUMS + f"const {chain},{short[-1]}={{}};"
    assert _read(f"{{a:{short[0]}}}", prefix) is not None


def test_a_reader_error_names_its_offset() -> None:
    err = ReaderError(42, "unexpected token")
    assert err.offset == 42
    assert str(err) == "unexpected token at character 42"


def test_the_collector_skips_an_enum_outside_its_grammar() -> None:
    text = (
        'var Rep=(e=>(e[e.A=0]="A",e[e.A=1]="A",e))(Rep||{}),'
        'Big=(e=>(e[e.A=9007199254740992]="A",e))(Big||{}),'
        'Str=(t=>(t.A="a",t.A="b",t))(Str||{}),'
        'Mix=(e=>(e[e.A=0]="A",e.B="b",e))(Mix||{}),'
        'Sur=(t=>(t.A="a",t.B="\\ud800",t))(Sur||{}),'
        'Deg=(t=>(t.C="\\u2103",t))(Deg||{});'
    )
    assert BundleText(text).enums == {"Deg": {"C": "\u2103"}}


def test_read_constant_gives_one_object_per_constant() -> None:
    bundle = BundleText(_ENUMS + "const Ref={name:Dk.bin},Two=[Ref,Ref];")
    two = bundle.read_constant("Two")
    assert two == [{"name": EnumRef("Dk", "bin", 1)}] * 2
    assert two[0] is two[1] is bundle.read_constant("Ref")
    with pytest.raises(ReaderError, match="defined 0 times"):
        bundle.read_constant("Missing")


@pytest.mark.parametrize("warm", [False, True])
def test_a_constant_read_before_keeps_the_bounds(warm: bool) -> None:
    deep = "[" * (MAX_DEPTH - 1) + "]" * (MAX_DEPTH - 1)
    names = [f"C{i}" for i in range(MAX_REFERENCES + 1)]
    chain = ",".join(
        f"{name}={{n:{names[i + 1]}}}" for i, name in enumerate(names[:-1])
    )
    bundle = BundleText(
        f"const Deep={deep},Fits=[Deep],Outer=[[Deep]],{chain},{names[-1]}={{}};"
    )
    if warm:
        bundle.read_constant("Deep")
        bundle.read_constant(names[1])
    with pytest.raises(ReaderError, match="nesting"):
        bundle.read_constant("Outer")
    with pytest.raises(ReaderError, match="reference chain"):
        bundle.read_constant(names[0])
    assert bundle.read_constant("Fits")[0] is bundle.read_constant("Deep")


@pytest.mark.parametrize(
    ("literal", "expected"),
    [
        ("[1+2*3-4,9- -4,-Me.B*2]", [3, 13, -10]),
        ("[1<<31,1<<32,-1|0,4294967297|0]", [-2147483648, 1, -1, 1]),
        ("[(Me.B),Me . B]", [EnumRef("Me", "B", 5)] * 2),
        ('["\\ud83d\\ude00"]', ["\U0001f600"]),
        ("{default:1,in:Me.B}", {"default": 1, "in": EnumRef("Me", "B", 5)}),
    ],
)
def test_the_reader_follows_javascript_values(literal: str, expected: object) -> None:
    assert _read(literal) == expected


@pytest.mark.parametrize(
    ("literal", "reason"),
    [
        ("[9--4]", "unexpected token '-'"),
        ("[--4]", "unexpected token '-'"),
        ("[01]", "number with a leading zero"),
        ("{a:-St.Trg}", "minus before a string"),
        ("[!2]", "unexpected token '!'"),
        ("{a:Me.1}", "unexpected token '1'"),
        ("{a 1}", "unexpected token '1'"),
        ("[1,]", "unexpected token ']'"),
        ("{a:Me.B(1)}", "call of B"),
        ("{a:this.x}", "unsupported word this"),
        ("{a:undefined}", "unsupported word undefined"),
        ("{a:1+Ref}", "unexpected token '}'"),
        ('{10:1,"10":2}', "repeated key '10'"),
        ("{9007199254740992:1}", "integer key outside the safe range"),
        ("[4503599627370496*2]", "result of * outside the safe range"),
        ("[1e3|1.5]", "operand of | is not an integer"),
        ("[1e999]", "number out of range"),
        ("[-1e999]", "number out of range"),
        ("[" + "9" * 400 + "]", "number out of range"),
        ('["a\nb"]', "unterminated string"),
        ("[!01]", "unexpected token '!'"),
        ("[void 01]", "unsupported word void"),
        ('["\\ud800"]', "lone surrogate"),
        ('["\\udc00"]', "lone surrogate"),
        ('["\\ud83d"]', "lone surrogate"),
        ('["\\ud83d\\x41"]', "lone surrogate"),
        ('["\\ude00\\ud83d"]', "lone surrogate"),
        ('["\\ud83d\\ude00\\ud83d"]', "lone surrogate"),
    ],
)
def test_the_reader_refuses_what_javascript_reads_otherwise(
    literal: str, reason: str
) -> None:
    with pytest.raises(ReaderError, match=_reason(reason)):
        _read(literal)


def test_the_reader_reports_the_text_boundaries() -> None:
    with pytest.raises(ReaderError, match="unexpected end of text at character 3"):
        BundleText("[1,").read_literal(0)
    with pytest.raises(ReaderError, match="offset outside the text"):
        BundleText("[]").read_literal(-1)


def test_an_ambiguous_member_names_the_second_enum() -> None:
    with pytest.raises(ReaderError) as caught:
        BundleText(_ENUMS).enum_with_member("u8")
    assert caught.value.offset == _ENUMS.index("(e=>(e[e.u8=7]")


@pytest.mark.parametrize("definition", ["X=[1,2].map(f)", "X={a:1}[k]", "X=[1]+1"])
def test_a_constant_that_continues_past_its_literal_is_refused(
    definition: str,
) -> None:
    bundle = BundleText(f"var {definition};const Y={{x:X}};")
    for name in ("X", "Y"):
        with pytest.raises(
            ReaderError, match=_reason("constant X continues past its literal")
        ):
            bundle.read_constant(name)


def test_a_constant_ends_at_a_separator_or_the_end_of_the_text() -> None:
    bundle = BundleText(
        "const A=[1],B=[2];function f(){const C=[3]}g(0,D=[4]);const E=[5]"
    )
    assert [bundle.read_constant(name) for name in "ABCDE"] == [
        [n] for n in range(1, 6)
    ]


@pytest.mark.parametrize(
    "assignment",
    [
        "function g(Ref=1){}",
        "Ref=f();",
        "Ref = [2];",
        "yield*Ref=1;",
        "yield* Ref=1;",
        "[...Ref=x];",
        "f(...Ref=x);",
    ],
)
def test_every_assignment_of_a_name_counts(assignment: str) -> None:
    bundle = BundleText(f"const Ref={{}};{assignment}const Y={{a:Ref}};")
    with pytest.raises(ReaderError, match=_reason("constant Ref defined 2 times")):
        bundle.read_constant("Y")


def test_a_comparison_an_arrow_or_a_property_assigns_nothing() -> None:
    text = "const Ref={a:1};if(Ref==q)h(Ref=>1),o.Ref=2,$Ref=3,Ref2=4;"
    assert BundleText(text).read_constant("Ref") == {"a": 1}
    with pytest.raises(
        ReaderError, match=_reason("constant x is not an object or array literal")
    ):
        BundleText("x=1;const Y={a:x};").read_constant("Y")


def test_the_constant_index_reads_whole_words_and_whitespace() -> None:
    text = "xvar a={};var\tb = [1],\n c\n=\n{k:1};"
    bundle = BundleText(text)
    assert bundle.constant_sites("a") == ()
    assert bundle.constant_sites("b") == (text.index("[1]"),)
    assert bundle.constant_sites("c") == (text.index("{k:1}"),)
    start = bundle.constant_sites("b")[0]
    assert bundle.constant_at(start) == ("b", start)
    assert bundle.read_constant("c") == {"k": 1}


def test_a_reason_quotes_at_most_40_characters_of_the_text() -> None:
    key = "k" * 100
    with pytest.raises(ReaderError) as caught:
        _read(f'{{"{key}":1,"{key}":2}}')
    assert caught.value.reason == "repeated key '" + "k" * 39 + "..."
    with pytest.raises(ReaderError) as caught:
        _read("{a:" + "f" * 100 + "(1)}")
    assert caught.value.reason == "call of " + "f" * 40 + "..."


_WRITTEN_CONSTANT = "constant Ref is written outside its definition"


@pytest.mark.parametrize(
    "write",
    [
        "Ref.a=2;",
        "Ref.a+=2;",
        "Ref.a-=2;",
        "Ref.a*=2;",
        "Ref.a/=2;",
        "Ref.a%=2;",
        "Ref.a**=2;",
        "Ref.a<<=2;",
        "Ref.a>>=2;",
        "Ref.a>>>=2;",
        "Ref.a&=2;",
        "Ref.a|=2;",
        "Ref.a^=2;",
        "Ref.a&&=2;",
        "Ref.a||=2;",
        "Ref.a??=2;",
        "Ref[0]=2;",
        'Ref["a"]=2;',
        "Ref[k[0]]=1;",
        "Ref[k[0]][j]=1;",
        "Ref[k[0],k[1]].a=1;",
        "Ref.a.b=2;",
        "Ref.a[0].b+=2;",
        "Ref .a [ 0 ]\n= 2;",
        "Ref+=1;",
        "Ref ||= 1;",
        "Object.assign(Ref,{a:2});",
        "Object.defineProperty(Ref,'a',{value:2});",
        "Object.defineProperties(Ref,{a:{value:2}});",
        "Object.setPrototypeOf(Ref,null);",
        "globalThis.Object.assign(Ref.a,{});",
        "Object . assign ( Ref ,{});",
        "delete Ref.a;",
        "delete Ref[0];",
        "delete(Ref.a);",
        "f(),delete Ref .a;",
        "yield*Ref.k=1;",
        "yield*Ref+=1;",
        "[...Ref.k=x];",
        "[...Ref[0]=x];",
        "[...Ref+=1];",
        "Ref++;",
        "Ref--;",
        "++Ref;",
        "--Ref;",
        "Ref.a++;",
        "Ref.a--;",
        "++Ref.a;",
        "--Ref[k].a;",
        "Ref.a --;",
        "Ref .a [ 0 ]\t++;",
        "Ref\n.a++;",
        "-- Ref.a;",
        "++\nRef.a;",
        "++(Ref.a);",
        "n&&Ref.a++;",
        "x=a+Ref.a++;",
        "x=-Ref.a--;",
        "x=a+ ++Ref.a;",
        "x=a- --Ref;",
        "for(;;)++Ref.a;",
        "[...Ref.a++];",
    ],
)
def test_a_write_to_a_constant_refuses_its_read(write: str) -> None:
    for text in (
        f"const Ref={{a:1}};{write}const Y={{a:Ref}};",
        f"{write}const Ref={{a:1}},Y={{a:Ref}};",
    ):
        bundle = BundleText(text)
        with pytest.raises(ReaderError, match=_reason(_WRITTEN_CONSTANT)):
            bundle.read_constant("Ref")
        with pytest.raises(ReaderError, match=_reason(_WRITTEN_CONSTANT)) as caught:
            bundle.read_constant("Y")
        assert caught.value.offset == text.index("{a:Ref}") + 3


@pytest.mark.parametrize(
    "other",
    [
        "if(Ref.a==1||Ref.a===1||Ref.a!=1||Ref.a!==1)g();",
        "if(Ref.a<=1||Ref.a>=1||Ref.a<1||Ref.a>1)g();",
        "h(Ref.a=>1);",
        "o.Ref.a=1,o.Ref=2,o[Ref.a]=3,$Ref.a=4,Ref2.a=5,a.Ref+=6;",
        "m.delete(Ref.a),Object.keys(Ref),Object.assign({},Ref),MyObject.assign(Ref);",
        "deleted(Ref.a),Objects.assign(Ref);",
        "x=Ref.a+1,y=Ref[0]-1,z=Ref.a?1:2;",
        "x=Ref[0],a[1]=2,o[Ref[0]]=3,o[Ref.a[0]]=4;",
        "x=y*Ref,z=y*Ref.a,w=[...Ref];",
        "a.Ref=1,a.Ref.k=2,a.Ref+=1,a. ..Ref=3;",
    ],
)
def test_a_read_or_a_write_to_another_name_leaves_a_constant_readable(
    other: str,
) -> None:
    bundle = BundleText(f"const Ref={{a:1}};{other}const Y={{a:Ref}};")
    assert bundle.read_constant("Y") == {"a": {"a": 1}}


@pytest.mark.parametrize(
    "other",
    [
        "i++,--j,k --,++ l;",
        "o.Ref++,++o.Ref,o.Ref.a--,--o.Ref[0],o[Ref.a]++,--o[Ref.a];",
        "Ref2++,$Ref--,_Ref++,++Ref2,--$Ref;",
        "x=a+++Ref.a,y=a---Ref.a,z=a +++Ref.a;",
        "x=Ref+ +1,y=Ref- -1,z=Ref+-1;",
        "Ref\n++i;",
        "Ref.a\n--i;",
        "a++\nRef.a;",
        "f().Ref++,(o).Ref--,--f().Ref;",
        "x=y+++Ref,z=i++<Ref.length;",
        "xreturn++Ref.a,undo--Ref,_in++Ref,$void++Ref,o.return++Ref;",
        "o.typeof--Ref.a,o.case++Ref;",
        "var u='return++Ref',v=`do--Ref`,w=\"#yield++Ref\";",
    ],
)
def test_an_increment_of_another_name_leaves_a_constant_readable(
    other: str,
) -> None:
    bundle = BundleText(f"const Ref={{a:1}};{other}const Y={{a:Ref}};")
    assert bundle.read_constant("Y") == {"a": {"a": 1}}


@pytest.mark.parametrize(
    "write",
    [
        "function f(){return++Ref.a}",
        "if(q)g();else++Ref.a;",
        "do++Ref.a;while(q);",
        "void++Ref;",
        "typeof--Ref.a;",
        "switch(q){case++Ref.a:}",
        "function*g(){yield++Ref.a}",
        "async function g(){await--Ref.a}",
        "function f(){throw++Ref.a}",
        "q in++Ref.a;",
        "for(x of++Ref.a);",
        "new++Ref;",
        "delete++Ref.a;",
        "q instanceof--Ref;",
        "return++(Ref.a);",
    ],
)
def test_a_prefix_operator_right_after_a_keyword_writes_its_operand(
    write: str,
) -> None:
    bundle = BundleText(f"const Ref={{a:1}};{write}const Y={{a:Ref}};")
    with pytest.raises(ReaderError, match=_reason(_WRITTEN_CONSTANT)):
        bundle.read_constant("Y")


@pytest.mark.parametrize("write", ["Ref. a=2;", "Ref.\na=2;", "Ref . a [ 0 ]\n= 2;"])
def test_a_gap_after_the_dot_is_no_member_write(write: str) -> None:
    # The scan takes a member name only right after its dot, as a minifier
    # writes it.
    bundle = BundleText(f"const Ref={{a:1}};{write}const Y={{a:Ref}};")
    assert bundle.read_constant("Y") == {"a": {"a": 1}}


@pytest.mark.parametrize(
    "write",
    [
        "Me.B=6;",
        "Me[5]=6;",
        "Me.B+=1;",
        "delete Me.B;",
        "Object.assign(Me);",
        "yield*Me.B=6;",
        "[...Me.B=6];",
        "Me.B++;",
        "--Me[5];",
    ],
)
def test_a_write_to_an_enum_refuses_its_use(write: str) -> None:
    bundle = BundleText(_ENUMS + write + "const Y={a:Me.B},K={[Me.B]:1},N=[-Me.B];")
    reason = _reason("enum Me is written outside its definition")
    for name in ("Y", "K", "N"):
        with pytest.raises(ReaderError, match=reason):
            bundle.read_constant(name)
    with pytest.raises(ReaderError, match=reason) as caught:
        bundle.enum_with_member("B")
    assert caught.value.offset == _ENUMS.index("(e=>(e[e.A=0]")
    assert bundle.enum_with_member("Trg") == "St"


@pytest.mark.parametrize(
    "write",
    [
        "x=Me.A=1;",
        "(Me.A=1);",
        ";Me.A=1;",
        "{Me.A=1}",
        "a?Me.A=1:0;",
        "q=>Me.A=1;",
        " Me.A=1;",
        "f(),Me.A=1;",
        "if(q)Me.A=1;",
        "{}Me.A=1;",
        "[Me.A=1];",
        "switch(q){case 0:Me.A=1}",
        "/*c*/Me.A=1;",
        "\tMe.A=1;",
        "\nMe.A=1;",
        "\u00a0Me.A=1;",
        "x&&Object.assign(Me,{});",
        "!delete Me.A;",
        "q||delete Me.A;",
    ],
)
def test_a_write_after_each_code_boundary_is_found(write: str) -> None:
    bundle = BundleText(_ENUMS + write + "const Y={a:Me.B};")
    with pytest.raises(
        ReaderError, match=_reason("enum Me is written outside its definition")
    ):
        bundle.read_constant("Y")


@pytest.mark.parametrize(
    "other",
    [
        'var u="?a=1&Ref=2";',
        'var u="x-Ref=2";',
        "var u=`Ref=2`;",
        'var u="#Ref=2";',
        'var u="\\\\Ref=2";',
        "var u='Ref.a=2';",
        'var u="Me.A=1";',
        'var u="x&Me.A=1";',
        'var u="Object.assign(Me)";',
        "var u='delete Me.A';",
        "var u=`delete Ref.a`;",
        'var u="#Object.assign(Ref)";',
        "var u='Ref++';",
        'var u="#Ref.a--";',
        'var u="C++Ref";',
        "var u=`Me--Ref`;",
    ],
)
def test_a_name_in_a_string_after_no_code_boundary_changes_nothing(
    other: str,
) -> None:
    bundle = BundleText(f"{_ENUMS}const Ref={{a:1}};{other}const Y={{r:Ref,m:Me.B}};")
    assert bundle.read_constant("Y") == {"r": {"a": 1}, "m": EnumRef("Me", "B", 5)}


@pytest.mark.parametrize(
    ("other", "reason"),
    [
        ('var u="see Me.A=1";', "enum Me is written outside its definition"),
        ("/* Ref=2 */", "constant Ref defined 2 times"),
    ],
    ids=["a string", "a comment"],
)
def test_a_name_after_a_space_in_a_string_or_comment_still_counts(
    other: str, reason: str
) -> None:
    bundle = BundleText(f"{_ENUMS}const Ref={{a:1}};{other}const Y={{r:Ref,m:Me.B}};")
    with pytest.raises(ReaderError, match=_reason(reason)):
        bundle.read_constant("Y")


def test_an_enum_iife_is_no_write_to_its_variable() -> None:
    bundle = BundleText(_ENUMS + "const Y={a:Me.B,s:St.Trg};")
    assert bundle.read_constant("Y") == {
        "a": EnumRef("Me", "B", 5),
        "s": EnumRef("St", "Trg", "trg"),
    }


def test_a_written_name_quotes_at_most_40_characters() -> None:
    name = "W" * 100
    bundle = BundleText(f"const {name}={{}};{name}.a=1;")
    with pytest.raises(ReaderError) as caught:
        bundle.read_constant(name)
    assert caught.value.reason == (
        f"constant {'W' * 40}... is written outside its definition"
    )


@pytest.mark.parametrize(
    "assignment",
    ["Me={};", "Me = f();", "function g(Me=1){}", "yield*Me=1;", "[...Me=x];"],
)
def test_a_reassigned_enum_refuses_its_use(assignment: str) -> None:
    bundle = BundleText(_ENUMS + assignment + "const Y={a:Me.B},K={[Me.B]:1};")
    reason = _reason("enum Me is assigned 2 times")
    for name in ("Y", "K"):
        with pytest.raises(ReaderError, match=reason):
            bundle.read_constant(name)
    with pytest.raises(ReaderError, match=reason):
        bundle.enum_with_member("B")


def test_a_reassigned_enum_that_no_read_uses_is_no_refusal() -> None:
    bundle = BundleText(_ENUMS + "Dk={};const Y={a:Me.B,s:St.Trg};")
    assert bundle.read_constant("Y") == {
        "a": EnumRef("Me", "B", 5),
        "s": EnumRef("St", "Trg", "trg"),
    }
    assert bundle.enum_with_member("B") == "Me"
    with pytest.raises(ReaderError, match=_reason("enum Dk is assigned 2 times")):
        bundle.enum_with_member("bin")


@pytest.mark.parametrize(
    ("other", "use"),
    [
        ('P=(e=>(e[e.B=1]="B",e[e.B=1]="B",e))(Me||{});', "Me.B"),
        ('P=(e=>(e[e.B=9007199254740992]="B",e))(Me||{});', "Me.B"),
        ('P=(t=>(t.Trg="\\ud800",t))(St||{});', "St.Trg"),
        ('P=(e=>(e[e.B=1]="B",e))(Me||{});', "Me.B"),
        ('(e=>(e[e.B=1]="B",e))(Me||{});', "Me.B"),
    ],
    ids=[
        "assigned to P, a repeated member",
        "assigned to P, an unsafe integer",
        "assigned to P, a lone surrogate",
        "assigned to P",
        "not assigned",
    ],
)
def test_an_enum_iife_not_taken_changes_its_variable(other: str, use: str) -> None:
    bundle = BundleText(_ENUMS + other + f"const Y={{a:{use}}};")
    enum, member = use.split(".")
    assert bundle.enums[enum][member] in (5, "trg")
    reason = _reason(f"enum {enum} is changed outside its definition")
    with pytest.raises(ReaderError, match=reason):
        bundle.read_constant("Y")
    with pytest.raises(ReaderError, match=reason):
        bundle.enum_with_member(member)


def test_an_enum_iife_not_taken_on_another_variable_changes_nothing() -> None:
    text = _ENUMS + 'P=(e=>(e[e.B=1]="B",e[e.B=1]="B",e))(Zz||{});const Y={a:Me.B};'
    assert BundleText(text).read_constant("Y") == {"a": EnumRef("Me", "B", 5)}


@pytest.mark.parametrize(
    "text",
    [
        'Me=5;X=(e=>(e[e.A=0]="A",e))(Me||{});',
        'var X=(e=>(e[e.A=0]="A",e))(Me||{});',
        '(e=>(e[e.A=0]="A",e))(Me||{});',
        'f();Me=(e=>(e[e.A=0]="A",e))(Me||{});',
        'xvar Me=(e=>(e[e.A=0]="A",e))(Me||{});',
        'var$ Me=(e=>(e[e.A=0]="A",e))(Me||{});',
        'varMe=(e=>(e[e.A=0]="A",e))(Me||{});',
        'var Me==(e=>(e[e.A=0]="A",e))(Me||{});',
        '$var Me=(e=>(e[e.A=0]="A",e))(Me||{});',
        'var Me+=(e=>(e[e.A=0]="A",e))(Me||{});',
        'x Me=(e=>(e[e.A=0]="A",e))(Me||{});',
        'var oMe=(e=>(e[e.A=0]="A",e))(Me||{});',
    ],
)
def test_an_enum_iife_assigned_to_another_name_is_not_collected(text: str) -> None:
    assert BundleText(text).enums == {}


@pytest.mark.parametrize(
    "declaration",
    ["var Me=", "let Me=", "const Me=", "f(),Me=", "var\tMe =\n", "x;var Me= ", ",Me="],
)
def test_an_enum_iife_assigned_to_its_own_variable_is_collected(
    declaration: str,
) -> None:
    bundle = BundleText(declaration + '(e=>(e[e.A=0]="A",e))(Me||{});')
    assert bundle.enums == {"Me": {"A": 0}}
