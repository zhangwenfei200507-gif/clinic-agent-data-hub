
import { getLocale, useLocale, type Locale } from '../../../shared/i18n'
import { localizeClinicalText } from '../../../shared/i18nData'

export function ReadableText({ text, repeatedHeading }: { text: string; repeatedHeading?: string }) {
  const locale = useLocale()
  return <div className="readable-text">
    {readableBlocks(text, repeatedHeading, locale).map((line, index) => <p key={index}>{line}</p>)}
  </div>
}


export function readableBlocks(text: string, repeatedHeading?: string, locale: Locale = getLocale()): string[] {
  const redacted = locale === 'en' ? '(PII Redacted)' : '（隐私信息已隐藏）'
  const heading = repeatedHeading && locale === 'en' ? localizeClinicalText(repeatedHeading, 'en') : repeatedHeading
  const cleaned = text
    .replace(/\[(?:PHONE|ID_CARD|IDCARD|NAME|PER|ADDRESS|ADDR|EMAIL|BANK_CARD|BANKCARD)_\d+\]/gi, redacted)
    .replace(/\r\n?/g, '\n')
    .replace(/[,，；;][ \t]*(?=\*{1,2}(?:严禁|禁止|切勿|务必))/g, '。\n')
    .replace(/\*+/g, '')
    .replace(/^[ \t]*#{1,6}[ \t]+/gm, '')
    .replace(/^[ \t]*[-+•][ \t]+/gm, '')
    .replace(/(?<=[。！？])(?=[^\s”’」』])/gu, '\n')
    .split('\n')
    .map(line => line.trim())
    .filter(line => line && line !== repeatedHeading)

  if (locale !== 'en') return cleaned
  return cleaned
    .map(line => localizeClinicalText(line, 'en'))
    .filter(line => line && line !== heading)
}
