'use strict';
// 別冊「共通部品一覧.docx」を作る。接続: generate_design.js が _maui_common_parts.py の行を渡して呼ぶ。

const fs = require('node:fs');
const { Document, Packer, Paragraph, TextRun, Table, TableRow, TableCell, HeadingLevel, WidthType, ShadingType,
    PageOrientation } = require('docx');

const FONT = 'Meiryo UI';
const WIDTHS = [4000, 5200, 6000];

function cell(text, width, header) {
    return new TableCell({
        width: { size: width, type: WidthType.DXA },
        margins: { top: 60, bottom: 60, left: 80, right: 80 },
        ...(header ? { shading: { fill: 'D9E2F3', type: ShadingType.CLEAR } } : {}),
        children: [new Paragraph({ children: [new TextRun({ text, font: FONT, size: 16, bold: header })] })]
    });
}

function row(values, header) {
    return new TableRow({ tableHeader: header, children: values.map((value, i) => cell(value, WIDTHS[i], header)) });
}

function writeCommonParts(rows, file) {
    const table = new Table({
        width: { size: WIDTHS.reduce((a, b) => a + b, 0), type: WidthType.DXA },
        columnWidths: WIDTHS,
        rows: [row(['ファイル', '役割', '使う画面'], true),
            ...rows.map(r => row([r.path, r.role, r.screens.join('、')], false))]
    });
    const document = new Document({
        sections: [{
            properties: { page: { size: { width: 11906, height: 16838, orientation: PageOrientation.LANDSCAPE },
                margin: { top: 720, right: 720, bottom: 720, left: 720 } } },
            children: [new Paragraph({ heading: HeadingLevel.HEADING_1,
                children: [new TextRun({ text: '共通部品一覧', font: FONT })] }), table]
        }]
    });
    return Packer.toBuffer(document).then(buffer => fs.writeFileSync(file, buffer, { flag: 'wx' }));
}

module.exports = { writeCommonParts };

if (require.main === module) {
    const [input, output] = process.argv.slice(2);
    writeCommonParts(JSON.parse(fs.readFileSync(input, 'utf8')).rows, output).catch(error => {
        console.error(error.message);
        process.exit(1);
    });
}
