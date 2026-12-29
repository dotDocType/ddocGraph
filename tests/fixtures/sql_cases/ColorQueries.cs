namespace Demo.Sql;

public class ColorQueries
{
    public async Task Upper()
    {
        await _db.QueryAsync<int>("SELECT * FROM DBO.COLOR");
    }

    public async Task Bracketed()
    {
        await _db.QueryAsync<int>("SELECT * FROM [dbo].[Color]");
    }

    public async Task Joined()
    {
        await _db.QueryAsync<int>("SELECT * FROM dbo.AccountRole");
    }
}
