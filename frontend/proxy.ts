import { NextRequest, NextResponse } from "next/server";

export function proxy(request: NextRequest) {
  const { pathname, search } = request.nextUrl;
  if (
    !pathname.startsWith("/labops") &&
    !pathname.startsWith("/researchops") &&
    !pathname.startsWith("/industryops") &&
    !pathname.startsWith("/q")
  ) {
    return NextResponse.next();
  }
  const requestHeaders = new Headers(request.headers);
  requestHeaders.set("x-labops-pathname", `${pathname}${search}`);
  return NextResponse.next({
    request: {
      headers: requestHeaders,
    },
  });
}

export const config = {
  matcher: [
    "/labops/:path*",
    "/researchops",
    "/researchops/:path*",
    "/industryops",
    "/industryops/:path*",
    "/q/:path*",
  ],
};
