type Frequency = 'high' | 'medium' | 'low';

export function FrequencyPicker({ value, onChange }: {
  value: Frequency;
  onChange: (value: Frequency) => void;
}) {
  return <label>선제개입 빈도
    <select value={value} onChange={event => onChange(event.target.value as Frequency)}>
      <option value="high">자주</option>
      <option value="medium">가끔</option>
      <option value="low">필요할 때만</option>
    </select>
  </label>;
}
