class NoBrowserCacheMiddleware:
    """Prevent browsers from caching authenticated pages or API data locally."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        user = getattr(request, 'user', None)
        is_api = request.path.startswith('/api/')
        if is_api or (user is not None and getattr(user, 'is_authenticated', False)):
            response['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0, private'
            response['Pragma'] = 'no-cache'
            response['Expires'] = '0'
        return response
