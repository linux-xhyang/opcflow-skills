// Keys are Herdr machine names; hosts are explicitly reviewed SSH aliases.
// Add a machine here only after checking that Core and SSH see the same files.
export const remoteTargets = Object.freeze({
  "yun-pc": Object.freeze({ method: "ssh", host: "yun-pc" }),
});
