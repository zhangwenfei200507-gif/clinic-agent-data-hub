
export function ReadableText({ text, repeatedHeading }: { text: string; repeatedHeading?: string }) {
  return <div className="readable-text">
    {readableBlocks(text, repeatedHeading).map((line, index) => <p key={index}>{line}</p>)}
  </div>
}


export function readableBlocks(text: string, repeatedHeading?: string): string[] {
  return text
    .replace(/\[(?:PHONE|ID_CARD|IDCARD|NAME|PER|ADDRESS|ADDR|EMAIL|BANK_CARD|BANKCARD)_\d+\]/gi, '（隐私信息已隐藏）')
    .replace(/\r\n?/g, '\n')
    .replace(/[,，；;][ \t]*(?=\*{1,2}(?:严禁|禁止|切勿|务必))/g, '。\n')
    .replace(/\*+/g, '')
    .replace(/^[ \t]*#{1,6}[ \t]+/gm, '')
    .replace(/^[ \t]*[-+•][ \t]+/gm, '')
    .replace(/(?<=[。！？])(?=[^\s”’」』])/gu, '\n')
    .split('\n')
    .map(line => line.trim())
    .filter(line => line && line !== repeatedHeading)
}
