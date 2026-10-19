// Left-to-right island inside any page direction: paths, commands, session and member names,
// numbers with units. <bdi dir="ltr"> keeps them from scrambling surrounding RTL text (XI).
export function Ltr({ value }: { value: string }) {
  return <bdi dir="ltr">{value}</bdi>;
}
