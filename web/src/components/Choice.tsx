/** 一组单选的按钮（"见了 / 改期了 / 没见成"之类）。 */
export function Choice<T extends string>({ legend, options, value, onChange }: {
  legend: string;
  options: { value: T; label: string }[];
  value: T | null;
  onChange: (v: T) => void;
}) {
  return (
    <fieldset className="choice">
      <legend className="choice-legend">{legend}</legend>
      <div className="choice-row" role="radiogroup" aria-label={legend}>
        {options.map((o) => (
          <button key={o.value} type="button" role="radio" aria-checked={value === o.value}
            className={`chip${value === o.value ? " chip-on" : ""}`} onClick={() => onChange(o.value)}>
            {o.label}
          </button>
        ))}
      </div>
    </fieldset>
  );
}
