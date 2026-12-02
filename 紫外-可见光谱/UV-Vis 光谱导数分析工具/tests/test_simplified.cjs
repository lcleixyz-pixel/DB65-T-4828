// Run with: node --test tests/test_simplified.cjs
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const test = require("node:test");

const page = fs.readFileSync(path.join(__dirname, "../../UV-Vis 光谱导数分析工具（简）.html"), "utf8");
const byId = new Map();
const document = {
    getElementById(id) {
        if (!byId.has(id)) byId.set(id, {addEventListener() {}});
        return byId.get(id);
    },
};
const app = vm.createContext({document, TextDecoder});
vm.runInContext(page.match(/<script>([\s\S]*?)<\/script>/)[1], app);
const fixture = name => fs.readFileSync(path.join(__dirname, "fixtures", name), "utf8");
const load = (name, unit) => app.parseSpectrum(fixture(name), name, unit);

test("UVPL percent/fraction and AvaSoft counts give matching A values", () => {
    const contents = [
        load("uvpl-percent.txt", "percent"), load("uvpl-fraction.txt"),
        load("avasoft-reflectance.txt"), load("avasoft-scope.txt"),
    ];
    for (const item of contents) {
        assert.equal(item.rows.length, 8);
        assert.equal(item.rows[0].wavelength, 400);
        assert.equal(item.rows[6].reflection_absorbance, null);
        assert.ok(item.rows[3].reflection_absorbance < 0);
        item.rows.forEach((row, i) => {
            assert.ok(Math.abs(row.reflection_absorbance - contents[0].rows[i].reflection_absorbance) < 1e-14);
        });
    }
    assert.equal(contents[0].rows[1].reflectance, undefined);
    assert.equal(contents[0].rows[1]["reflectance%"], 50);
    assert.equal(contents[3].metadata["来源软件"], "AvaSoft");
    assert.throws(() => load("uvpl-percent.txt"), /未标明/);
    assert.equal(load("avasoft-reflectance.txt", "fraction").rows[1]["reflectance%"], 50);
});

test("direct A wins with reordered columns and blank A stays blank", () => {
    const item = load("avasoft-direct-a.txt");
    assert.equal(item.types[0], "reflection_absorbance");
    assert.equal(item.rows[1].reflection_absorbance, 0.31);
    assert.equal(item.rows[1]["reflectance%"], 50);
    assert.equal(item.rows[1].counts, 600);
    assert.equal(item.rows[6].reflection_absorbance, null);
    assert.match(item.notices[0], /Other settings/);
    assert.match(item.notices[1], /406 nm/);
});

test("suspicious reflectance units block parsing until confirmed", () => {
    const high = "400 80\n401 70\n402 60\n403 50\n404 40\n405 30";
    const low = "400 0.8\n401 0.7\n402 0.6\n403 0.5\n404 0.4\n405 0.3";
    for (const [source, unit, warning] of [
        [high, "fraction", /当前选择为小数/],
        [low, "percent", /当前选择为百分数/],
        ["WaveLength\tR (小数)\n" + high.replaceAll(" ", "\t"), "percent", /文件列名标注为小数/],
        ["WaveLength\tR [%]\n" + low.replaceAll(" ", "\t"), "fraction", /文件列名标注为百分数/],
    ]) {
        assert.throws(() => app.parseSpectrum(source, "unit.txt", unit), warning);
    }
    const corrected = app.parseSpectrum(high, "fixed.txt", "percent");
    assert.ok(Math.abs(corrected.rows[0].reflection_absorbance + Math.log10(0.8)) < 1e-14);
    const confirmed = app.parseSpectrum(low, "dark.txt", "percent", true);
    assert.equal(confirmed.metadata["反射率单位"], "%");
    assert.match(confirmed.metadata["反射率单位核对"], /操作者已确认/);
    assert.ok(Math.abs(confirmed.rows[0].reflection_absorbance + Math.log10(0.008)) < 1e-14);
});

test("headerless missing reflectance reports the actual line", () => {
    for (const [source, line] of [["400 20\n401 \n402 30", 2], ["400 \n401 20\n402 30", 1]]) {
        assert.throws(() => app.parseSpectrum(source, "short.txt", "percent"),
                      new RegExp("第 " + line + " 行只有 1 列，缺少反射率"));
    }
});

test("counts-only export and explicit transmission use the right labels", () => {
    const scope = fixture("avasoft-scope.txt").replace("Sample [counts]", "Counts");
    const invalid = scope.replace("400,00;105;100;1100", "400,00;105;100;100");
    assert.equal(app.parseSpectrum(invalid, "bad.txt").rows[0].reflection_absorbance, null);
    const text = fixture("avasoft-reflectance.txt").replace("Reflectance", "Transmittance");
    const loaded = app.parseSpectrum(text, "t.txt");
    assert.equal(loaded.rows[1].reflection_absorbance, undefined);
    assert.ok(Math.abs(loaded.rows[1].transmission_absorbance - 0.3010299956639812) < 1e-14);
});

test("unknown columns are reported instead of being taken by position", () => {
    for (const [text, error] of [
        ["400;100;500;0.2", /缺少列名/],
        ["Wavelength;Unknown\n400;10", /Unknown/],
        ["x,y\n400,10\n401,20", /无法识别的表头/],
        ["Wavelength [cm-1];R [%]\n400;10", /须使用 nm/],
        ["Wavelength;R [%]\n400;10\n400;20", /重复波长/],
        ["Wavelength;R [%]\n400;10 xyz", /无效数值/],
    ]) {
        assert.throws(() => app.parseSpectrum(text, "invalid.txt"), error);
    }
});

test("CSV preserves separate columns, metadata, and unprocessed rows", () => {
    app.mockSpectrum = app.parseSpectrum(fixture("avasoft-direct-a.txt"), "=A,#.sample.txt");
    const csv = vm.runInContext(
        'spectrum = mockSpectrum; analysisInput.value = "reflection_absorbance";' +
        'processingParameters = {"平滑": "SG 窗口 21 点", "一阶导数": "SG 窗口 21 点"};' +
        'processedData = [{x: 401, raw: 0.31, smooth: 0.3, d1: 0.2, d2: 0.1}]; buildCSV()',
        app,
    );
    assert.match(csv, /"# 来源文件名","'=A,#\.sample\.txt"/);
    assert.match(csv, /"# 来源软件","AvaSoft"/);
    assert.match(csv, /"# 一阶导数","SG 窗口 21 点"/);
    assert.match(csv, /"# 导入提示"[^\r\n]*406 nm/);
    assert.match(csv, /A=−log10\(R\)/);
    assert.match(csv, /"原始反射率 \(%\)".*"反射表观吸光度 \(A，无量纲\)"/);
    assert.match(csv, /^401,50,0.31,600,600,100,1100,0.31,0.3,0.2,0.1\r?$/m);
    assert.match(csv, /^406,0,,100,100,100,1100,,,,\r?$/m);
});
