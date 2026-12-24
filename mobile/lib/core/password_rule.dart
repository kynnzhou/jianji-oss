/// 口令位数下限。与服务端 `backend/main.py` 的 `MIN_PASS_LEN`（8）保持一致：
/// 服务端才是准绳，这里的本地校验只是提前提示——此前注册页写 8、改密码页写 6，
/// 在改密码页输 6 位会本地放行、提交后才被服务端拒掉（Round68 收口成一个来源）。
const int kMinPassLen = 8;

/// 表单校验：够长返回 null，否则返回给用户看的那句提示。
String? passLenError(String? value) =>
    (value ?? '').length < kMinPassLen ? '密码至少 $kMinPassLen 位' : null;
